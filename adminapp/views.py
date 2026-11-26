from datetime import date, datetime, time, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import Sum, Count, Q
from django.utils import timezone
from django.http import JsonResponse
from django.contrib import messages

from momoapi.models import *
from momoapi.permissions import boutiques_autorisees_ids


def _jour(d):
    """Bornes [début, fin[ d'une journée dans le fuseau du serveur.
    (Les lookups « date__date » ne renvoient rien sous MySQL sans tables
    de fuseaux horaires.)"""
    debut = timezone.make_aware(datetime.combine(d, time.min))
    return debut, debut + timedelta(days=1)


def staff_required(view_func):
    return user_passes_test(lambda u: u.is_authenticated and u.is_staff, login_url='/dashboard/login/')(view_func)


# ══════════════════════════════════════════════════════════════════════════
#  LANDING PAGE
# ══════════════════════════════════════════════════════════════════════════

def home(request):
    return render(request, 'home.html')


def paiement_retour(request):
    """Page affichée dans le navigateur après un paiement FedaPay (callback_url).
    L'app mobile ferme elle-même la fenêtre de paiement et vérifie le statut
    via l'API ; cette page ne sert qu'à donner un retour visuel à l'utilisateur."""
    return render(request, 'paiement_retour.html')


def conditions_utilisation(request):
    return render(request, 'conditions_utilisation.html')


def politique_confidentialite(request):
    return render(request, 'politique_confidentialite.html')


def demande_suppression_compte(request):
    """
    Page publique (accessible depuis l'app mobile ET le web, requis par les
    politiques Play Store sur la suppression de compte) permettant de
    demander la suppression d'un compte en fournissant son numéro de
    téléphone et/ou son email.
    """
    envoye = False
    if request.method == 'POST':
        telephone = request.POST.get('telephone', '').strip()
        email     = request.POST.get('email', '').strip().lower()
        raison    = request.POST.get('raison', '').strip()
        confirme  = request.POST.get('confirmation') == 'on'

        if not telephone and not email:
            messages.error(request, "Veuillez indiquer votre numéro de téléphone ou votre adresse email.")
        elif not confirme:
            messages.error(request, "Veuillez confirmer que vous comprenez les conséquences de la suppression.")
        else:
            DemandeSuppressionCompte.objects.create(telephone=telephone, email=email, raison=raison)
            envoye = True

    return render(request, 'suppression_compte.html', {'envoye': envoye})


# ══════════════════════════════════════════════════════════════════════════
#  AUTH
# ══════════════════════════════════════════════════════════════════════════

def login_view(request):
    if request.user.is_authenticated and request.user.is_staff:
        return redirect('dashboard:accueil')

    error = None
    if request.method == 'POST':
        email    = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=email, password=password)
        if user and user.is_staff:
            login(request, user)
            return redirect(request.GET.get('next', 'dashboard:accueil'))
        error = "Identifiants incorrects ou accès non autorisé."

    return render(request, 'dashboard/login.html', {'error': error})


def logout_view(request):
    logout(request)
    return redirect('dashboard:login')


# ══════════════════════════════════════════════════════════════════════════
#  OFFRES — Basic est gratuit et permanent : tout utilisateur sans abonnement
#  payant actif est sur Basic, même sans ligne d'abonnement.
# ══════════════════════════════════════════════════════════════════════════

def _abonnements_payants_actifs():
    return Abonnement.objects.filter(
        statut='actif', fin__gte=date.today(), pack__prix_mensuel__gt=0,
    )


def _repartition_offres():
    """Nombre d'utilisateurs par offre effective (Basic inclus), toutes les offres affichées."""
    par_pack = dict(
        _abonnements_payants_actifs()
        .values_list('pack__cle')
        .annotate(total=Count('utilisateur', distinct=True))
    )
    nb_payants = _abonnements_payants_actifs().values('utilisateur').distinct().count()
    lignes = []
    for pack in Pack.objects.filter(actif=True).order_by('prix_mensuel'):
        total = Utilisateur.objects.count() - nb_payants if pack.cle == 'basic' else par_pack.get(pack.cle, 0)
        lignes.append({'pack__nom': pack.nom, 'pack__cle': pack.cle, 'total': total})
    return lignes


def _offre_effective(utilisateur):
    abo = _abonnements_payants_actifs().filter(utilisateur=utilisateur).select_related('pack').first()
    return abo.pack if abo else Pack.objects.filter(cle='basic').first()


# ══════════════════════════════════════════════════════════════════════════
#  ACCUEIL — VUE D'ENSEMBLE
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def accueil(request):
    today      = timezone.localdate()
    hier       = today - timedelta(days=1)
    ce_mois    = today.replace(day=1)
    mois_passe = (ce_mois - timedelta(days=1)).replace(day=1)

    # ── KPIs principaux ──
    kpis = {
        'total_utilisateurs':   Utilisateur.objects.count(),
        'nouveaux_ce_mois':     Utilisateur.objects.filter(date_inscription__gte=_jour(ce_mois)[0]).count(),
        'total_boutiques':      Boutique.objects.filter(active=True).count(),
        'total_transactions':   Transaction.objects.count(),
        'transactions_auj':     Transaction.objects.filter(date__gte=_jour(today)[0], date__lt=_jour(today)[1]).count(),
        'total_avis':           Avis.objects.count(),
        'avis_non_lus':         Avis.objects.filter(lu=False).count(),
        'abonnements_payants':  _abonnements_payants_actifs().count(),
    }

    # ── Volume transactions 7 derniers jours ──
    tx_7j = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        debut, fin = _jour(d)
        cnt = Transaction.objects.filter(date__gte=debut, date__lt=fin).count()
        tx_7j.append({'date': d.strftime('%d/%m'), 'count': cnt})

    # ── Répartition par type ──
    tx_types = Transaction.objects.values('type').annotate(total=Count('id'))
    type_data = {t['type']: t['total'] for t in tx_types}

    # ── Top boutiques par transactions ──
    top_boutiques = (
        Boutique.objects.filter(active=True)
        .annotate(nb_tx=Count('transactions'))
        .order_by('-nb_tx')[:5]
    )

    # ── Dernières transactions ──
    dernieres_tx = Transaction.objects.select_related('boutique', 'effectuee_par', 'sim').order_by('-date')[:8]

    # ── Répartition des utilisateurs par offre ──
    abo_par_pack = _repartition_offres()

    # ── Nouveaux utilisateurs 30j ──
    users_30j = []
    for i in range(29, -1, -1):
        d = today - timedelta(days=i)
        cnt = Utilisateur.objects.filter(date_inscription__gte=_jour(d)[0], date_inscription__lt=_jour(d)[1]).count()
        users_30j.append({'date': d.strftime('%d/%m'), 'count': cnt})

    context = {
        'page': 'accueil',
        'kpis': kpis,
        'tx_7j': tx_7j,
        'type_data': type_data,
        'top_boutiques': top_boutiques,
        'dernieres_tx': dernieres_tx,
        'abo_par_pack': abo_par_pack,
        'users_30j': users_30j,
    }
    return render(request, 'dashboard/accueil.html', context)


# ══════════════════════════════════════════════════════════════════════════
#  UTILISATEURS
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def utilisateurs(request):
    q        = request.GET.get('q', '')
    filtre   = request.GET.get('filtre', 'tous')  # tous | verifie | non_verifie | staff

    qs = Utilisateur.objects.prefetch_related('abonnements').order_by('-date_inscription')

    if q:
        qs = qs.filter(
            Q(email__icontains=q) |
            Q(nom__icontains=q) |
            Q(prenom__icontains=q)
        )
    if filtre == 'verifie':
        qs = qs.filter(is_verified=True)
    elif filtre == 'non_verifie':
        qs = qs.filter(is_verified=False)
    elif filtre == 'staff':
        qs = qs.filter(is_staff=True)

    return render(request, 'dashboard/utilisateurs.html', {
        'page': 'utilisateurs',
        'users': qs,
        'q': q,
        'filtre': filtre,
        'total': qs.count(),
    })


@staff_required
def utilisateur_detail(request, user_id):
    user = get_object_or_404(Utilisateur, id=user_id)
    boutiques = MembreBoutique.objects.filter(utilisateur=user, actif=True).select_related('boutique').annotate(
        nb_sims=Count('boutique__sims', filter=Q(boutique__sims__active=True), distinct=True),
    )
    abonnements = Abonnement.objects.filter(utilisateur=user).select_related('pack').order_by('-cree_le')
    offre = _offre_effective(user)
    abonnement_payant = _abonnements_payants_actifs().filter(utilisateur=user).first()
    transactions = Transaction.objects.filter(effectuee_par=user).order_by('-date')[:10]
    avis = Avis.objects.filter(utilisateur=user).order_by('-cree_le')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'toggle_staff':
            user.is_staff = not user.is_staff
            user.save()
            messages.success(request, f"Statut staff modifié pour {user.email}.")
        elif action == 'toggle_active':
            user.is_active = not user.is_active
            user.save()
            messages.success(request, f"Compte {'activé' if user.is_active else 'désactivé'}.")
        elif action == 'toggle_commercial':
            user.is_commercial = not user.is_commercial
            user.save()
            messages.success(request, f"Accès commercial {'activé' if user.is_commercial else 'retiré'} pour {user.email}.")
        elif action == 'toggle_verified':
            user.is_verified = not user.is_verified
            user.save()
            messages.success(request, f"Vérification modifiée.")
        return redirect('dashboard:utilisateur_detail', user_id=user_id)

    return render(request, 'dashboard/utilisateur_detail.html', {
        'page': 'utilisateurs',
        'u': user,
        'boutiques': boutiques,
        'abonnements': abonnements,
        'offre': offre,
        'abonnement_payant': abonnement_payant,
        'transactions': transactions,
        'avis': avis,
    })


# ══════════════════════════════════════════════════════════════════════════
#  BOUTIQUES
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def boutiques(request):
    q      = request.GET.get('q', '')
    filtre = request.GET.get('filtre', 'actives')

    qs = Boutique.objects.select_related('proprietaire').annotate(
        nb_membres=Count('membres', filter=Q(membres__actif=True), distinct=True),
        nb_sims=Count('sims', filter=Q(sims__active=True), distinct=True),
        nb_transactions=Count('transactions', distinct=True),
    ).order_by('-cree_le')

    if q:
        qs = qs.filter(Q(nom__icontains=q) | Q(proprietaire__email__icontains=q))
    if filtre == 'actives':
        qs = qs.filter(active=True)
    elif filtre == 'inactives':
        qs = qs.filter(active=False)

    # Offre effective du propriétaire de chaque boutique (Basic par défaut)
    offres = {
        a['utilisateur_id']: a['pack__nom']
        for a in _abonnements_payants_actifs().values('utilisateur_id', 'pack__nom')
    }
    basic = Pack.objects.filter(cle='basic').first()
    qs = list(qs)
    for b in qs:
        b.offre = offres.get(b.proprietaire_id, basic.nom if basic else 'Basic')

    return render(request, 'dashboard/boutiques.html', {
        'page': 'boutiques',
        'boutiques': qs,
        'q': q,
        'filtre': filtre,
        'total': len(qs),
    })


@staff_required
def boutique_detail(request, boutique_id):
    boutique = get_object_or_404(Boutique, id=boutique_id)
    membres  = MembreBoutique.objects.filter(boutique=boutique).select_related('utilisateur')
    sims = list(Sim.objects.filter(boutique=boutique, active=True).order_by('operateur', 'cree_le'))
    soldes_par_operateur = [
        {
            'operateur': op,
            'sims': [s for s in sims if s.operateur == op],
            'total': sum(s.solde for s in sims if s.operateur == op),
        }
        for op in ('MTN', 'Moov', 'Celtiis')
    ]
    caisse = SoldeOperateur.objects.filter(boutique=boutique, operateur='Caisse').first()
    caisse = caisse.montant if caisse else 0
    transactions = Transaction.objects.filter(boutique=boutique).select_related('effectuee_par', 'sim').order_by('-date')[:15]

    # Stats transactions
    stats = Transaction.objects.filter(boutique=boutique).aggregate(
        total_depots=Sum('montant', filter=Q(type='Depot')),
        total_retraits=Sum('montant', filter=Q(type='Retrait')),
        total_credits=Sum('montant', filter=Q(type='Credit')),
        total_depenses=Sum('montant', filter=Q(type='Depense')),
        total_commissions=Sum('commission'),
        nombre_depots=Count('id', filter=Q(type='Depot')),
        nombre_retraits=Count('id', filter=Q(type='Retrait')),
        nombre_credits=Count('id', filter=Q(type='Credit')),
        nombre_depenses=Count('id', filter=Q(type='Depense')),
    )
    stats = {k: v or 0 for k, v in stats.items()}
    stats['benefice_net'] = stats['total_commissions'] - stats['total_depenses']

    if request.method == 'POST' and request.POST.get('action') == 'toggle_active':
        boutique.active = not boutique.active
        boutique.save()
        messages.success(request, f"Boutique {'activée' if boutique.active else 'désactivée'}.")
        return redirect('dashboard:boutique_detail', boutique_id=boutique_id)

    return render(request, 'dashboard/boutique_detail.html', {
        'page': 'boutiques',
        'boutique': boutique,
        'membres': membres,
        'soldes_par_operateur': soldes_par_operateur,
        'caisse': caisse,
        'total_soldes': sum(g['total'] for g in soldes_par_operateur) + caisse,
        'transactions': transactions,
        'stats': stats,
        'offre_proprietaire': _offre_effective(boutique.proprietaire),
        # Au-delà de la limite de l'offre du propriétaire (abonnement expiré)
        'suspendue': boutique.active and boutique.id not in boutiques_autorisees_ids(boutique.proprietaire),
    })


# ══════════════════════════════════════════════════════════════════════════
#  TRANSACTIONS
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def transactions_view(request):
    q          = request.GET.get('q', '')
    type_filtre = request.GET.get('type', '')
    op_filtre  = request.GET.get('operateur', '')
    date_debut = request.GET.get('date_debut', '')
    date_fin   = request.GET.get('date_fin', '')

    qs = Transaction.objects.select_related('boutique', 'effectuee_par', 'sim').order_by('-date')

    if q:
        qs = qs.filter(
            Q(numero_client__icontains=q) |
            Q(nom_client__icontains=q) |
            Q(reference__icontains=q) |
            Q(boutique__nom__icontains=q) |
            Q(sim__nom__icontains=q) |
            Q(sim__numero__icontains=q)
        )
    if type_filtre:
        qs = qs.filter(type=type_filtre)
    if op_filtre:
        qs = qs.filter(operateur=op_filtre)
    try:
        if date_debut:
            qs = qs.filter(date__gte=_jour(date.fromisoformat(date_debut))[0])
        if date_fin:
            qs = qs.filter(date__lt=_jour(date.fromisoformat(date_fin))[1])
    except ValueError:
        messages.error(request, "Dates invalides.")

    totaux = qs.aggregate(
        total_montant=Sum('montant'),
        total_commissions=Sum('commission'),
    )

    return render(request, 'dashboard/transactions.html', {
        'page': 'transactions',
        'transactions': qs[:100],
        'total': qs.count(),
        'q': q,
        'type_filtre': type_filtre,
        'op_filtre': op_filtre,
        'date_debut': date_debut,
        'date_fin': date_fin,
        'totaux': totaux,
    })


@staff_required
def transaction_detail(request, tx_id):
    """Affiche le détail complet d'une transaction"""
    tx = get_object_or_404(Transaction.objects.select_related('boutique', 'sim', 'effectuee_par'), id=tx_id)
    # L'impact sur la SIM et la Caisse est calculé par les filtres « momo »
    return render(request, 'dashboard/transaction_detail.html', {
        'page': 'transactions',
        'tx': tx,
    })


# ══════════════════════════════════════════════════════════════════════════
#  ABONNEMENTS
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def abonnements_view(request):
    today  = date.today()
    filtre = request.GET.get('filtre', 'actifs')
    q      = request.GET.get('q', '')

    qs = Abonnement.objects.select_related('utilisateur', 'pack').order_by('-cree_le')

    if filtre == 'actifs':
        qs = qs.filter(statut='actif', fin__gte=today)
    elif filtre == 'expires':
        qs = qs.filter(Q(statut='expire') | Q(fin__lt=today))
    elif filtre == 'annules':
        qs = qs.filter(statut='annule')

    if q:
        qs = qs.filter(utilisateur__email__icontains=q)

    packs = Pack.objects.all()
    abo_par_pack = _repartition_offres()

    return render(request, 'dashboard/abonnements.html', {
        'page': 'abonnements',
        'abonnements': qs,
        'total': qs.count(),
        'filtre': filtre,
        'q': q,
        'packs': packs,
        'abo_par_pack': abo_par_pack,
    })


# ══════════════════════════════════════════════════════════════════════════
#  AVIS
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def avis_view(request):
    filtre = request.GET.get('filtre', 'tous')

    qs = Avis.objects.select_related('utilisateur').order_by('-cree_le')
    if filtre == 'non_lus':
        qs = qs.filter(lu=False)
    elif filtre == 'lus':
        qs = qs.filter(lu=True)

    if request.method == 'POST':
        avis_id = request.POST.get('avis_id')
        action  = request.POST.get('action')
        avis    = get_object_or_404(Avis, id=avis_id)
        if action == 'marquer_lu':
            avis.lu = True
            avis.save()
        elif action == 'supprimer':
            avis.delete()
            messages.success(request, "Avis supprimé.")
        return redirect(f"?filtre={filtre}")

    return render(request, 'dashboard/avis.html', {
        'page': 'avis',
        'avis_list': qs,
        'total': qs.count(),
        'non_lus': Avis.objects.filter(lu=False).count(),
        'filtre': filtre,
    })


# ══════════════════════════════════════════════════════════════════════════
#  DEMANDES DE SUPPRESSION DE COMPTE
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def demandes_suppression_view(request):
    filtre = request.GET.get('filtre', 'en_attente')

    qs = DemandeSuppressionCompte.objects.order_by('-cree_le')
    if filtre != 'tous':
        qs = qs.filter(statut=filtre)

    if request.method == 'POST':
        demande_id = request.POST.get('demande_id')
        action     = request.POST.get('action')
        demande    = get_object_or_404(DemandeSuppressionCompte, id=demande_id)

        if action == 'supprimer_compte':
            contact = demande.email or demande.telephone
            utilisateur = None
            if demande.email:
                utilisateur = Utilisateur.objects.filter(email__iexact=demande.email).first()
            if not utilisateur and demande.telephone:
                utilisateur = Utilisateur.objects.filter(telephone=demande.telephone).first()

            if utilisateur:
                utilisateur.delete()
                messages.success(request, f"Compte {contact} supprimé définitivement.")
            else:
                messages.warning(request, f"Aucun compte trouvé pour {contact} (peut-être déjà supprimé).")
            demande.statut    = 'traitee'
            demande.traite_le = timezone.now()
            demande.save()
        elif action == 'rejeter':
            demande.statut    = 'rejetee'
            demande.traite_le = timezone.now()
            demande.save()
            messages.success(request, "Demande rejetée.")

        return redirect(f"{request.path}?filtre={filtre}")

    return render(request, 'dashboard/demandes_suppression.html', {
        'page': 'demandes_suppression',
        'demandes': qs,
        'total': qs.count(),
        'en_attente': DemandeSuppressionCompte.objects.filter(statut='en_attente').count(),
        'filtre': filtre,
    })


# ══════════════════════════════════════════════════════════════════════════
#  PACKS
# ══════════════════════════════════════════════════════════════════════════

@staff_required
def packs_view(request):
    today = date.today()
    packs = Pack.objects.annotate(
        nb_abonnes=Count('abonnement', filter=Q(
            abonnement__statut='actif', abonnement__fin__gte=today
        ))
    ).order_by('prix_mensuel')

    return render(request, 'dashboard/packs.html', {
        'page': 'packs',
        'packs': packs,
    })

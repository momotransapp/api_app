"""
Prospection terrain.

- Côté commercial (/prospection/) : un utilisateur marqué « commercial » (ou un
  membre du staff) se connecte avec son compte MomoTrans, remplit une fiche de
  diagnostic par cabine visitée et retrouve ses fiches.
- Côté admin (/dashboard/prospection/) : toutes les fiches, filtres, relances
  en retard et statut de suivi.
"""
import csv
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import user_passes_test
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from momoapi.models import FicheProspection, Utilisateur


def peut_prospecter(user):
    return user.is_authenticated and user.is_active and (user.is_commercial or user.is_staff)


commercial_required = user_passes_test(peut_prospecter, login_url='/prospection/connexion/')
staff_required = user_passes_test(lambda u: u.is_authenticated and u.is_staff, login_url='/dashboard/login/')

CHAMPS_MULTIPLES = {
    'gestion_actuelle': FicheProspection.GESTION_CHOICES,
    'operateurs': FicheProspection.OPERATEUR_CHOICES,
    'organisation': FicheProspection.ORGANISATION_CHOICES,
}


class FicheForm(forms.ModelForm):
    gestion_actuelle = forms.MultipleChoiceField(
        choices=FicheProspection.GESTION_CHOICES, required=False, widget=forms.CheckboxSelectMultiple)
    operateurs = forms.MultipleChoiceField(
        choices=FicheProspection.OPERATEUR_CHOICES, required=False, widget=forms.CheckboxSelectMultiple)
    organisation = forms.MultipleChoiceField(
        choices=FicheProspection.ORGANISATION_CHOICES, required=False, widget=forms.CheckboxSelectMultiple)
    date_visite = forms.DateTimeField(
        input_formats=['%Y-%m-%dT%H:%M'],
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'))
    date_suivi = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    class Meta:
        model = FicheProspection
        fields = [
            'nom_cabine', 'nom_contact', 'telephone_contact', 'quartier_ville', 'date_visite',
            'gestion_actuelle', 'gestion_autre', 'operateurs', 'operateur_autre', 'organisation',
            'difficulte_1', 'difficulte_2', 'difficulte_3', 'fonction_presentee', 'reaction',
            'objection', 'prochaine_action', 'prochaine_action_autre', 'date_suivi', 'notes',
        ]
        widgets = {'reaction': forms.RadioSelect, 'prochaine_action': forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance._state.adding:
            for champ in CHAMPS_MULTIPLES:
                self.initial[champ] = [v for v in getattr(self.instance, champ).split(',') if v]
        elif not self.initial.get('date_visite'):
            self.initial['date_visite'] = timezone.localtime().replace(second=0, microsecond=0)

    def _joindre(self, champ):
        return ','.join(self.cleaned_data.get(champ) or [])

    def clean_gestion_actuelle(self):
        return self._joindre('gestion_actuelle')

    def clean_operateurs(self):
        return self._joindre('operateurs')

    def clean_organisation(self):
        return self._joindre('organisation')


# ══════════════════════════════════════════════════════════════════════════
#  CÔTÉ COMMERCIAL
# ══════════════════════════════════════════════════════════════════════════

def connexion(request):
    if peut_prospecter(request.user):
        return redirect('prospection:liste')
    error = None
    if request.method == 'POST':
        user = authenticate(request, username=request.POST.get('email', '').strip(),
                            password=request.POST.get('password', ''))
        if user and peut_prospecter(user):
            login(request, user)
            return redirect('prospection:liste')
        error = ("Identifiants incorrects, ou ce compte n'a pas l'accès commercial. "
                 "Demandez à l'administrateur de l'activer.")
    return render(request, 'prospection/connexion.html', {'error': error})


def deconnexion(request):
    logout(request)
    return redirect('prospection:connexion')


@commercial_required
def liste(request):
    fiches = FicheProspection.objects.filter(commercial=request.user)
    aujourd_hui = timezone.localdate()
    return render(request, 'prospection/liste.html', {
        'fiches': fiches,
        'a_relancer': fiches.filter(statut='a_suivre', date_suivi__lte=aujourd_hui).count(),
        'cette_semaine': fiches.filter(date_visite__gte=timezone.now() - timedelta(days=7)).count(),
    })


@commercial_required
def fiche(request, fiche_id=None):
    instance = None
    if fiche_id:
        filtre = {} if request.user.is_staff else {'commercial': request.user}
        instance = get_object_or_404(FicheProspection, id=fiche_id, **filtre)
    form = FicheForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        if not obj.commercial_id:
            obj.commercial = request.user
        obj.save()
        messages.success(request, f"Fiche « {obj.nom_cabine} » enregistrée.")
        return redirect('prospection:liste')
    return render(request, 'prospection/fiche.html', {'form': form, 'instance': instance})


# ══════════════════════════════════════════════════════════════════════════
#  CÔTÉ ADMIN
# ══════════════════════════════════════════════════════════════════════════

def _filtrer(request):
    qs = FicheProspection.objects.select_related('commercial')
    f = {k: request.GET.get(k, '') for k in ('q', 'commercial', 'reaction', 'statut')}
    if f['q']:
        qs = qs.filter(Q(nom_cabine__icontains=f['q']) | Q(quartier_ville__icontains=f['q'])
                       | Q(nom_contact__icontains=f['q']) | Q(telephone_contact__icontains=f['q']))
    if f['commercial']:
        qs = qs.filter(commercial_id=f['commercial'])
    if f['reaction']:
        qs = qs.filter(reaction=f['reaction'])
    if f['statut'] == 'en_retard':
        qs = qs.filter(statut='a_suivre', date_suivi__lt=timezone.localdate())
    elif f['statut']:
        qs = qs.filter(statut=f['statut'])
    return qs, f


@staff_required
def dashboard_liste(request):
    qs, f = _filtrer(request)
    if request.GET.get('export') == 'csv':
        return _export_csv(qs)
    tout = FicheProspection.objects.all()
    aujourd_hui = timezone.localdate()
    return render(request, 'dashboard/prospection.html', {
        'page': 'prospection',
        'fiches': qs,
        'total': qs.count(),
        'filtres': f,
        'kpi': {
            'total': tout.count(),
            'interesses': tout.filter(reaction__in=['tres_interesse', 'interesse']).count(),
            'en_retard': tout.filter(statut='a_suivre', date_suivi__lt=aujourd_hui).count(),
            'convertis': tout.filter(statut='converti').count(),
        },
        'par_commercial': (tout.values('commercial__id', 'commercial__prenom', 'commercial__nom')
                           .annotate(total=Count('id'),
                                     convertis=Count('id', filter=Q(statut='converti')))
                           .order_by('-total')),
        'commerciaux': Utilisateur.objects.filter(Q(is_commercial=True) | Q(fiches_prospection__isnull=False))
                                          .distinct().order_by('prenom'),
        'reactions': FicheProspection.REACTION_CHOICES,
        'statuts': FicheProspection.STATUT_CHOICES,
        'query': request.GET.urlencode(),
    })


@staff_required
def dashboard_detail(request, fiche_id):
    obj = get_object_or_404(FicheProspection.objects.select_related('commercial'), id=fiche_id)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'suivi':
            statut = request.POST.get('statut')
            if statut in dict(FicheProspection.STATUT_CHOICES):
                obj.statut = statut
            obj.note_admin = request.POST.get('note_admin', '').strip()
            obj.save()
            messages.success(request, "Suivi mis à jour.")
        elif action == 'supprimer':
            obj.delete()
            messages.success(request, "Fiche supprimée.")
            return redirect('dashboard:prospection')
        return redirect('dashboard:prospection_detail', fiche_id=fiche_id)
    return render(request, 'dashboard/prospection_detail.html', {
        'page': 'prospection', 'f': obj, 'statuts': FicheProspection.STATUT_CHOICES,
    })


def _export_csv(qs):
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="prospection_momotrans.csv"'
    resp.write('﻿')  # Excel lit l'UTF-8 correctement avec le BOM
    w = csv.writer(resp, delimiter=';')
    w.writerow(['Date visite', 'Commercial', 'Cabine', 'Contact', 'Téléphone', 'Quartier / ville',
                'Gestion actuelle', 'Opérateurs', 'Organisation', 'Difficultés', 'Fonction présentée',
                'Réaction', 'Objection', 'Prochaine action', 'Date de suivi', 'Statut', 'Notes', 'Note admin'])
    for f in qs:
        gestion = f.gestion_liste() + ([f.gestion_autre] if f.gestion_autre else [])
        operateurs = f.operateurs_liste() + ([f.operateur_autre] if f.operateur_autre else [])
        action = f.get_prochaine_action_display()
        if f.prochaine_action_autre:
            action = f"{action} : {f.prochaine_action_autre}" if action else f.prochaine_action_autre
        w.writerow([
            timezone.localtime(f.date_visite).strftime('%d/%m/%Y %H:%M'),
            f"{f.commercial.prenom} {f.commercial.nom}" if f.commercial else '',
            f.nom_cabine, f.nom_contact, f.telephone_contact, f.quartier_ville,
            ', '.join(gestion), ', '.join(operateurs), ', '.join(f.organisation_liste()),
            ' | '.join(f.difficultes()), f.fonction_presentee, f.get_reaction_display(), f.objection,
            action, f.date_suivi.strftime('%d/%m/%Y') if f.date_suivi else '',
            f.get_statut_display(), f.notes, f.note_admin,
        ])
    return resp

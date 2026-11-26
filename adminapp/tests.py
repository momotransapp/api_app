from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from momoapi.models import Boutique, Pack, SoldeOperateur, Sim, Transaction, Utilisateur


class DashboardSimsTests(TestCase):
    """Les pages du dashboard affichent les SIM et l'impact des opérations."""

    def setUp(self):
        self.admin = Utilisateur.objects.create_superuser('admin@example.com', 'x', nom='A', prenom='A')
        self.client.force_login(self.admin)
        self.boutique = Boutique.objects.create(proprietaire=self.admin, nom='Ets Test')
        SoldeOperateur.objects.create(boutique=self.boutique, operateur='Caisse', montant=5000)
        self.sim = Sim.objects.create(
            boutique=self.boutique, operateur='MTN', nom='SIM dépôt', numero='+2290197426830', solde=33000,
        )
        self.depot = Transaction.objects.create(
            boutique=self.boutique, type='Depot', operateur='MTN', sim=self.sim,
            montant=Decimal('1500'), numero_client='97000000',
        )
        self.depense = Transaction.objects.create(
            boutique=self.boutique, type='Depense', operateur='Caisse', montant=Decimal('700'), motif='Eau',
        )

    def test_pages_principales(self):
        for nom in ('dashboard:accueil', 'dashboard:transactions', 'dashboard:boutiques', 'dashboard:utilisateurs'):
            self.assertEqual(self.client.get(reverse(nom)).status_code, 200, nom)

    def test_detail_boutique_affiche_les_sims(self):
        r = self.client.get(reverse('dashboard:boutique_detail', args=[self.boutique.id]))
        self.assertContains(r, 'SIM dépôt')
        self.assertContains(r, '+2290197426830')
        self.assertContains(r, 'Soldes par SIM')
        self.assertContains(r, '38000')  # total SIM + Caisse

    def test_detail_transaction_impacts(self):
        r = self.client.get(reverse('dashboard:transaction_detail', args=[self.depot.id]))
        self.assertContains(r, 'SIM dépôt')
        self.assertContains(r, '↓ -1 500')   # SIM débitée
        self.assertContains(r, '↑ +1 500')   # Caisse créditée
        r = self.client.get(reverse('dashboard:transaction_detail', args=[self.depense.id]))
        self.assertContains(r, '− Dépense')
        self.assertContains(r, '↓ -700')

    def test_liste_filtres(self):
        r = self.client.get(reverse('dashboard:transactions'), {'q': 'SIM dépôt'})
        self.assertEqual(r.context['total'], 1)
        r = self.client.get(reverse('dashboard:transactions'), {'type': 'Depense'})
        self.assertEqual(r.context['total'], 1)
        r = self.client.get(reverse('dashboard:transactions'), {'date_debut': 'pas-une-date'})
        self.assertEqual(r.status_code, 200)

    def test_offres_selon_la_nouvelle_politique(self):
        # Sans abonnement payant, l'utilisateur est sur Basic (gratuit)
        Pack.objects.get_or_create(cle='basic', defaults={'nom': 'Basic', 'max_boutiques': 1})
        r = self.client.get(reverse('dashboard:accueil'))
        repartition = {a['pack__cle']: a['total'] for a in r.context['abo_par_pack']}
        self.assertEqual(repartition['basic'], 1)
        self.assertEqual(r.context['kpis']['abonnements_payants'], 0)

        # Deux boutiques avec Basic : la plus récente est suspendue
        deuxieme = Boutique.objects.create(proprietaire=self.admin, nom='Cabine 2')
        r = self.client.get(reverse('dashboard:boutique_detail', args=[deuxieme.id]))
        self.assertTrue(r.context['suspendue'])
        self.assertContains(r, 'Suspendue')
        r = self.client.get(reverse('dashboard:boutique_detail', args=[self.boutique.id]))
        self.assertFalse(r.context['suspendue'])
        self.assertContains(r, 'Dépôts (1)')
        self.assertContains(r, 'Dépenses (1)')

        r = self.client.get(reverse('dashboard:boutiques'))
        self.assertContains(r, 'Basic')
        self.assertEqual(self.client.get(reverse('dashboard:utilisateur_detail', args=[self.admin.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('dashboard:abonnements')).status_code, 200)


class ProspectionTests(TestCase):
    """Fiche de visite remplie par un commercial et suivie dans le dashboard."""

    def setUp(self):
        from datetime import date, timedelta
        self.hier = date.today() - timedelta(days=1)
        self.admin = Utilisateur.objects.create_superuser('admin@example.com', 'x', nom='A', prenom='A')
        self.commercial = Utilisateur.objects.create_user(
            email='com@example.com', password='Passe!123', nom='Dossou', prenom='Ali', is_commercial=True)
        self.client_simple = Utilisateur.objects.create_user(
            email='user@example.com', password='Passe!123', nom='U', prenom='U')

    def _fiche(self, **extra):
        data = {
            'nom_cabine': 'Cabine Espoir', 'quartier_ville': 'Akpakpa, Cotonou',
            'date_visite': '2026-11-20T10:30', 'gestion_actuelle': ['cahier', 'memoire'],
            'operateurs': ['MTN', 'Moov'], 'organisation': ['agents'], 'difficulte_1': 'Erreurs de calcul',
            'reaction': 'tres_interesse', 'prochaine_action': 'demonstration',
            'date_suivi': self.hier.isoformat(), 'telephone_contact': '97000000',
        }
        data.update(extra)
        return data

    def test_acces_reserve_aux_commerciaux(self):
        r = self.client.post(reverse('prospection:connexion'), {'email': 'user@example.com', 'password': 'Passe!123'})
        self.assertContains(r, "accès commercial")
        self.assertEqual(self.client.get(reverse('prospection:liste')).status_code, 302)

    def test_commercial_cree_une_fiche_suivie_par_l_admin(self):
        from momoapi.models import FicheProspection
        r = self.client.post(reverse('prospection:connexion'), {'email': 'com@example.com', 'password': 'Passe!123'})
        self.assertRedirects(r, reverse('prospection:liste'))
        self.assertContains(self.client.get(reverse('prospection:nouvelle')), 'Fiche de diagnostic')
        r = self.client.post(reverse('prospection:nouvelle'), self._fiche())
        self.assertRedirects(r, reverse('prospection:liste'))
        f = FicheProspection.objects.get()
        self.assertEqual((f.commercial, f.gestion_actuelle, f.operateurs), (self.commercial, 'cahier,memoire', 'MTN,Moov'))
        self.assertTrue(f.suivi_en_retard)
        # Modification : les cases déjà cochées sont pré-remplies
        r = self.client.get(reverse('prospection:modifier', args=[f.id]))
        self.assertContains(r, 'value="memoire"')
        self.assertContains(r, 'checked')

        self.client.force_login(self.admin)
        r = self.client.get(reverse('dashboard:prospection'))
        self.assertContains(r, 'Cabine Espoir')
        self.assertContains(r, 'En retard')
        r = self.client.post(reverse('dashboard:prospection_detail', args=[f.id]),
                             {'action': 'suivi', 'statut': 'converti', 'note_admin': 'Inscrit le 22/11'})
        f.refresh_from_db()
        self.assertEqual(f.statut, 'converti')
        csv = self.client.get(reverse('dashboard:prospection') + '?export=csv').content.decode('utf-8')
        self.assertIn('Cabine Espoir', csv)
        self.assertIn('Cahier, Mémoire / calcul manuel', csv)

    def test_un_commercial_ne_voit_pas_les_fiches_des_autres(self):
        from momoapi.models import FicheProspection
        autre = Utilisateur.objects.create_user(email='c2@example.com', password='x', nom='B', prenom='B', is_commercial=True)
        f = FicheProspection.objects.create(commercial=autre, nom_cabine='Cabine B', quartier_ville='Calavi')
        self.client.force_login(self.commercial)
        self.assertEqual(self.client.get(reverse('prospection:modifier', args=[f.id])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('prospection:liste')), 'Cabine B')

    def test_admin_donne_l_acces_commercial(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('dashboard:utilisateur_detail', args=[self.client_simple.id]), {'action': 'toggle_commercial'})
        self.client_simple.refresh_from_db()
        self.assertTrue(self.client_simple.is_commercial)

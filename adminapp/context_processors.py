def dashboard_badges(request):
    """Compteurs affichés dans les badges de la barre latérale du dashboard,
    disponibles sur toutes les pages sans que chaque vue ait à les recalculer."""
    if not (request.user.is_authenticated and request.user.is_staff):
        return {}

    from django.utils import timezone
    from momoapi.models import Avis, DemandeSuppressionCompte, FicheProspection
    return {
        'relances_en_retard': FicheProspection.objects.filter(
            statut='a_suivre', date_suivi__lt=timezone.localdate()).count(),
        'avis_non_lus': Avis.objects.filter(lu=False).count(),
        'demandes_suppression_en_attente': DemandeSuppressionCompte.objects.filter(statut='en_attente').count(),
    }

from django.urls import path
from . import prospection

app_name = 'prospection'

urlpatterns = [
    path('',                         prospection.liste,       name='liste'),
    path('connexion/',               prospection.connexion,   name='connexion'),
    path('deconnexion/',             prospection.deconnexion, name='deconnexion'),
    path('nouvelle/',                prospection.fiche,       name='nouvelle'),
    path('<uuid:fiche_id>/',         prospection.fiche,       name='modifier'),
]

from django.urls import path
from . import prospection, views

app_name = 'dashboard'

urlpatterns = [
    path('login/',  views.login_view,  name='login'),
    path('logout/', views.logout_view, name='logout'),

    path('',                                        views.accueil,              name='accueil'),
    path('utilisateurs/',                           views.utilisateurs,         name='utilisateurs'),
    path('utilisateurs/<uuid:user_id>/',            views.utilisateur_detail,   name='utilisateur_detail'),
    path('boutiques/',                              views.boutiques,            name='boutiques'),
    path('boutiques/<uuid:boutique_id>/',           views.boutique_detail,      name='boutique_detail'),
    path('transactions/',                           views.transactions_view,    name='transactions'),
    path('transactions/<uuid:tx_id>/',              views.transaction_detail,   name='transaction_detail'),
    path('abonnements/',                            views.abonnements_view,     name='abonnements'),
    path('avis/',                                   views.avis_view,            name='avis'),
    path('demandes-suppression/',                   views.demandes_suppression_view, name='demandes_suppression'),
    path('packs/',                                  views.packs_view,           name='packs'),
    path('prospection/',                            prospection.dashboard_liste,  name='prospection'),
    path('prospection/<uuid:fiche_id>/',            prospection.dashboard_detail, name='prospection_detail'),
]
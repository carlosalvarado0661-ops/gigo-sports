from django.urls import path

from . import organize_views as org
from . import pwa, views

app_name = 'events'

urlpatterns = [
    path('', views.home, name='home'),
    path('sports/', views.sport_picker, name='sports'),
    path('sports/<slug:slug>/', views.sport_home, name='sport_home'),
    path('partner/<int:entry_id>/', views.partner_respond, name='partner_respond'),
    path('partner/<int:entry_id>/change/', views.partner_change, name='partner_change'),
    path('manifest.webmanifest', pwa.manifest, name='manifest'),
    path('sw.js', pwa.service_worker, name='service_worker'),
    path('offline/', pwa.offline, name='offline'),
    path('events/', views.public_events, name='public_events'),
    path('me/', views.my_events, name='my_events'),
    path('join/', views.join_with_code, name='join_code'),
    path('join/<str:code>/', views.invite, name='invite'),
    path('e/<slug:slug>/', views.event_detail, name='detail'),
    path('e/<slug:slug>/schedule/', views.event_schedule, name='schedule'),
    path('e/<slug:slug>/schedule/<int:number>/', views.event_schedule, name='schedule_meeting'),
    path('e/<slug:slug>/standings/', views.event_standings, name='standings'),
    path('e/<slug:slug>/register/', views.join, name='join'),
    path('e/<slug:slug>/me/', views.event_me, name='me'),
    path('e/<slug:slug>/qr.svg', views.event_qr, name='qr'),
    path('m/<int:match_id>/score/', views.match_score, name='match_score'),
    path('m/<int:match_id>/dispute/', views.match_dispute, name='match_dispute'),

    # Organizer dashboard
    path('organize/', org.dashboard, name='org_dashboard'),
    path('organize/new/', org.event_create, name='org_event_new'),
    path('organize/start/', org.organizer_start, name='org_start'),
    path('organize/requests/', org.organizer_requests, name='org_requests'),
    path('organize/<slug:slug>/', org.event_hub, name='org_event'),
    path('organize/<slug:slug>/edit/', org.event_edit, name='org_event_edit'),
    path('organize/<slug:slug>/quick/', org.event_quick, name='org_event_quick'),
    path('organize/<slug:slug>/divisions/new/', org.division_form, name='org_division_new'),
    path('organize/<slug:slug>/divisions/<int:division_id>/', org.division_form, name='org_division_edit'),
    path('organize/<slug:slug>/divisions/<int:division_id>/playoffs/', org.playoffs_view, name='org_playoffs'),
    path('organize/<slug:slug>/roster/', org.roster_view, name='org_roster'),
    path('organize/<slug:slug>/entries/<int:entry_id>/withdraw/', org.withdraw_view, name='org_withdraw'),
    path('organize/<slug:slug>/entries/<int:entry_id>/substitute/', org.substitute_view, name='org_substitute'),
    path('organize/<slug:slug>/meetings/new/', org.meeting_new, name='org_meeting_new'),
    path('organize/<slug:slug>/meetings/<int:number>/', org.meeting_planner, name='org_meeting'),
    path('organize/<slug:slug>/meetings/<int:number>/analyze/', org.meeting_analyze, name='org_meeting_analyze'),
    path('organize/<slug:slug>/meetings/<int:number>/generate/', org.meeting_generate, name='org_meeting_generate'),
    path('organize/<slug:slug>/meetings/<int:number>/publish/', org.meeting_publish, name='org_meeting_publish'),
    path('organize/<slug:slug>/meetings/<int:number>/proposal/', org.meeting_proposal, name='org_meeting_proposal'),
    path('organize/<slug:slug>/meetings/<int:number>/delete/', org.meeting_delete, name='org_meeting_delete'),
    path('organize/<slug:slug>/meetings/<int:number>/add-match/', org.match_add, name='org_match_add'),
    path('organize/<slug:slug>/matches/<int:match_id>/', org.match_edit, name='org_match_edit'),
    path('organize/<slug:slug>/matches/<int:match_id>/move/', org.match_move, name='org_match_move'),
    path('organize/<slug:slug>/matches/<int:match_id>/cancel/', org.match_cancel, name='org_match_cancel'),
    path('organize/<slug:slug>/matches/<int:match_id>/delete/', org.match_delete, name='org_match_delete'),
    path('organize/<slug:slug>/courts/', org.court_view, name='org_courts'),
    path('organize/<slug:slug>/staff/', org.staff_view, name='org_staff'),
]

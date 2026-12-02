from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('analytics/', views.analytics_view, name='analytics'),
    path('decisions/', views.decision_log, name='decision_log'),
    path('decisions/export/', views.export_decisions_csv, name='export_decisions_csv'),
    path('sessions/with-decisions/', views.sessions_with_decisions, name='sessions_with_decisions'),
    path('session/create/', views.create_session, name='create_session'),
    path('session/<int:session_id>/', views.session_detail, name='session_detail'),
    path('session/<int:session_id>/delete/', views.delete_session, name='delete_session'),
    path('session/<int:session_id>/decide/', views.decide_file, name='decide_file'),
    path('session/<int:session_id>/undo/', views.undo_decision, name='undo_decision'),
    path('session/<int:session_id>/finalize/', views.finalize_session, name='finalize_session'),
    path('drive/connect/', views.google_drive_connect, name='google_drive_connect'),
    path('drive/callback/', views.google_drive_callback, name='google_drive_callback'),
    path('drive/disconnect/', views.google_drive_disconnect, name='google_drive_disconnect'),
    path('drive/import/', views.drive_import_start, name='drive_import_start'),
    path('drive/import/<int:import_id>/', views.drive_import_step, name='drive_import_step'),
    path('drive/contents/', views.google_drive_contents, name='google_drive_contents'),
    path('drive/folders/', views.google_drive_folders, name='google_drive_folders'),
    path('drive/folders/create/', views.google_drive_create_folder, name='google_drive_create_folder'),
    path('drive/file/<int:media_file_id>/preview/', views.drive_file_preview, name='drive_file_preview'),
]

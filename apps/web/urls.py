from django.urls import path
from . import api, views

app_name = "web"

urlpatterns = [
    # Pages
    path("", views.workspace_view, name="workspace"),
    path("runs/<int:run_id>/", views.report_view, name="report"),
    path("runs/<int:run_id>/diff/", views.diff_view, name="diff"),
    path("eval/", views.eval_lab_view, name="eval_lab"),
    path("models/", views.models_config_view, name="models_config"),
    path("health/", views.health_view, name="health"),
    # Core REST & SSE APIs (Section 7 + Enhancements)
    path("api/projects/", api.projects_endpoint, name="api_projects"),
    path("api/projects/<int:project_id>/", api.project_detail_endpoint, name="api_project_detail"),
    path("api/projects/<int:project_id>/versions/", api.project_versions_endpoint, name="api_project_versions"),
    path("api/versions/<int:version_id>/clarify/", api.version_clarify_endpoint, name="api_version_clarify"),
    path("api/projects/<int:project_id>/reviews/", api.project_reviews_endpoint, name="api_project_reviews"),
    path("api/reviews/<int:run_id>/stream/", api.review_stream_endpoint, name="api_review_stream"),
    path("api/reviews/<int:run_id>/export.md", api.review_export_md_endpoint, name="api_review_export_md"),
    path("api/reviews/<int:run_id>/diff.md", api.review_export_diff_md_endpoint, name="api_review_export_diff_md"),
    path("api/reviews/<int:run_id>/checklist/", api.review_checklist_endpoint, name="api_review_checklist"),
    path("api/reviews/<int:run_id>/", api.review_detail_endpoint, name="api_review_detail"),
    path("api/demo/load/<slug:case_slug>/", api.demo_load_endpoint, name="api_demo_load"),
    path("api/eval/run/", api.eval_run_endpoint, name="api_eval_run"),
    path("api/eval/download/<str:fmt>/", api.eval_download_endpoint, name="api_eval_download"),
    # Auth (Lightweight Optional Accounts)
    path("api/auth/register/", api.auth_register_endpoint, name="api_auth_register"),
    path("api/auth/login/", api.auth_login_endpoint, name="api_auth_login"),
    path("api/auth/logout/", api.auth_logout_endpoint, name="api_auth_logout"),
    path("api/auth/me/", api.auth_me_endpoint, name="api_auth_me"),
    # User Cloud Encrypted Key Vault & Guest BYOK Test
    path("api/models/byok/test/", api.byok_test_endpoint, name="api_byok_test"),
    path("api/models/user-profile/", api.user_model_profile_endpoint, name="api_user_model_profile"),
    path("api/models/user-profile/<int:profile_id>/test/", api.user_model_profile_test_endpoint, name="api_user_model_profile_test"),
    path("api/models/user-profile/<int:profile_id>/", api.user_model_profile_delete_endpoint, name="api_user_model_profile_delete"),
    # System LLM Profiles
    path("api/models/profile/", api.model_profile_endpoint, name="api_model_profile"),
    path("api/models/profile/<int:profile_id>/test/", api.model_profile_test_endpoint, name="api_model_profile_test"),
    path("api/models/profile/<int:profile_id>/", api.model_profile_delete_endpoint, name="api_model_profile_delete"),
]

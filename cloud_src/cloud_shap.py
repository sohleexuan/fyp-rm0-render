"""Configure the shared PostgreSQL explanation store for the hosted service."""
from fyp_replay_api.postgres_saved_shap import PostgresSavedShapService


class NeonSavedShapService(PostgresSavedShapService):
    store_unavailable_code = 'CLOUD_SHAP_STORE_UNAVAILABLE'
    store_conflict_code = 'CLOUD_SHAP_STORE_CONFLICT'
    binding_conflict_code = 'CLOUD_SHAP_BINDING_CONFLICT'

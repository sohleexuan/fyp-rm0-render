"""Positive public projections. Private evidence dictionaries are never echoed."""
from .schemas import ActualResultResponse, InputsResponse, ModelVersionResponse, ReplayResponse


def project_replay(record: ReplayResponse) -> ReplayResponse:
    return ReplayResponse(
        catalog_id=record.catalog_id, catalog_revision=record.catalog_revision,
        fixture_key=record.fixture_key, replay_record_id=record.replay_record_id,
        model_version_id=record.model_version_id, input_snapshot_id=record.input_snapshot_id,
        availability=record.availability, reason_code=record.reason_code, content_sha256=record.content_sha256,
        time=record.time, wdl=record.wdl, ou=record.ou, poisson=record.poisson, warnings=record.warnings,
    )


def project_inputs(record: InputsResponse) -> InputsResponse:
    return InputsResponse(
        catalog_id=record.catalog_id, catalog_revision=record.catalog_revision,
        fixture_key=record.fixture_key, replay_record_id=record.replay_record_id,
        input_snapshot_id=record.input_snapshot_id, availability=record.availability,
        reason_code=record.reason_code, features=record.features, quality=record.quality,
        quality_origin=record.quality_origin, warnings=record.warnings,
    )


def project_actual(record: ActualResultResponse) -> ActualResultResponse:
    return ActualResultResponse(catalog_id=record.catalog_id, catalog_revision=record.catalog_revision,
        fixture_key=record.fixture_key, availability=record.availability,
        reason_code=record.reason_code, result=record.result)


def project_model(record: ModelVersionResponse) -> ModelVersionResponse:
    return ModelVersionResponse(catalog_id=record.catalog_id, catalog_revision=record.catalog_revision,
        model_version_id=record.model_version_id, bundle_id=record.bundle_id,
        components=record.components, limitations=record.limitations)

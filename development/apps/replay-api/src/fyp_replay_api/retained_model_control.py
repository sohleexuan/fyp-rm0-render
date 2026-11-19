"""Read-only composition of the packaged, qualified three-task registry."""
from copy import deepcopy
from pathlib import Path

from .controlled_models import (
    ActivationStore, ControlledModelService, PinnedEvidence, VersionError, candidate_versions, verify_pin,
)
from .saved_shap_binding import strict_json


APPLICATION_SHA256 = "7e284758bbefad8f29c9cebac31cfeb4e362c2ce3637b406aa36516e0da6a243"
REGISTRY_SHA256 = "505bd71f3d8a863c25f7e815ef8c3a7e30ad4ed358be03e6b1cdfdc254465707"
MODEL_DIRECTORY = ".runtime/fr42-application-model-control-01"
RETAINED_CONTENT = {
    "wdl": "51daaf38238b8dc3512872603a22de334cd17ca8c5d3b003a738035e4f38736c",
    "ou": "f8cb7930e904dffeac909010264906da270b8eecee78c55822ca1ecf62804d05",
    "goals": "a4f3303443a0bc461590ae1752b3a682cb02e486d2e8f4844128a3a387ac9316",
}


def verify_retained_pin(pin):
    verify_pin(pin)
    if ("runtime_binding" in pin or any(
        "training" in version["content"]
        or version["content_sha256"] != RETAINED_CONTENT[task]
        for task, version in pin["tasks"].items()
    )):
        raise VersionError("CLOUD_RETAINED_VERSION_REQUIRED", 503)
    return pin


class _FrozenActivationStore:
    """A captured original event chain, validated by the original store reader."""

    def __init__(self, path):
        from fyp_replay_api.candidate_runtime_policy import read_exact

        self.path = Path(path).resolve()
        raw, _ = read_exact(self.path, REGISTRY_SHA256, 2_000_000)
        snapshot = ActivationStore(self.path).read()
        after, _ = read_exact(self.path, REGISTRY_SHA256, 2_000_000)
        if raw != after:
            raise VersionError("REGISTRY_UNAVAILABLE", 503)
        _retained_pin_from_snapshot(snapshot)
        self._snapshot = deepcopy(snapshot)

    def read(self):
        return deepcopy(self._snapshot)

    def activate(self, *args, **kwargs):
        raise VersionError("ACTIVATION_NOT_AUTHORIZED", 403)


def _retained_pin_from_snapshot(snapshot):
    from fyp_replay_api.controlled_models import execution_pin_from_events

    return verify_retained_pin(execution_pin_from_events(snapshot))


def build_retained_control(development_root, *, registry_path=None):
    """Capture the existing retained selections, decisions and activation chain.

    Historical Windows roots remain in the original config as provenance. This
    composition never constructs its training-candidate runtime authority.
    """
    from fyp_replay_api.admin_model_versions import ModelVersionService
    from fyp_replay_api.candidate_runtime_policy import read_exact

    root = Path(development_root).resolve()
    raw, _ = read_exact(root / "apps/replay-api/config/model-control-application.json",
                        APPLICATION_SHA256, 65_536)
    config = strict_json(raw)
    selected = {"wdl": config["retained_wdl_version"], **config["selected_versions"]}
    if set(selected) != set(RETAINED_CONTENT) or any(
        selected[task]["content_sha256"] != content
        for task, content in RETAINED_CONTENT.items()
    ):
        raise VersionError("MODEL_APPLICATION_VERSION_MISMATCH", 503)
    references = {}
    documents = []
    for task in RETAINED_CONTENT:
        slot = "retained_wdl" if task == "wdl" else task
        for kind in ("qualification", "approval"):
            name = slot + "_" + kind
            reference = deepcopy(config["references"][name])
            path = root / MODEL_DIRECTORY / (name.replace("_", "-") + ".json")
            decision, _ = read_exact(path, reference["sha256"], 65_536)
            references[name] = reference
            documents.append((reference["id"], decision, reference["sha256"]))
    evidence = PinnedEvidence(documents)
    reader = ModelVersionService(root=root.parent / "fyp")

    def catalogue():
        entries = candidate_versions(reader)
        if len(entries) != 3:
            raise VersionError("MODEL_APPLICATION_VERSION_MISMATCH", 503)
        for version in entries:
            task = version["task"]
            target = selected[task]
            if ({key: version[key] for key in ("version_id", "content_sha256")} != target
                    or "training" in version["content"]):
                raise VersionError("MODEL_APPLICATION_VERSION_MISMATCH", 503)
            slot = "retained_wdl" if task == "wdl" else task
            qualification = references[slot + "_qualification"]
            approval = references[slot + "_approval"]
            if (not evidence.verifies(qualification, version, "qualification")
                    or not evidence.verifies(approval, version, "activation_approval",
                                             qualification_reference=qualification)):
                raise VersionError("MODEL_APPLICATION_DECISION_UNVERIFIED", 503)
            version.update(review_state="validated", qualification=deepcopy(qualification),
                           approval=deepcopy(approval))
        return entries

    registry = _FrozenActivationStore(
        registry_path or root / MODEL_DIRECTORY / "activations.json"
    )
    control = ControlledModelService(catalogue, enabled=True, activation_authorized=False,
                                    execution_authorized=True, store=registry, evidence=evidence)
    # Exercise original eligibility checks now, before the server accepts work.
    names = [name for version in catalogue()
             for name in version["content"]["feature_configuration"]["raw_features"]]
    verify_retained_pin(control.resolve(names, "increment-1-v1"))
    return control

"""Portable launchers for the three fixed retained model components.

The application supplies the packaged development root beside the original
``fyp`` source tree. Numerical work remains in the original worker modules,
with their authenticated artifact loader and complete execution bindings.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from fyp_replay_api.controlled_models import (
    ActivationStore, ControlledModelService, PinnedEvidence, VersionError,
    candidate_versions, digest, pin_result_association, verify_execution_result,
    verify_pin,
)
from fyp_replay_api.preview_process import PreviewProcess
from fyp_replay_api.saved_shap_process import SavedShapProcess
from fyp_replay_api.saved_shap_binding import (
    Unavailable, require, strict_json, validate_explanation, validate_request,
)
from fyp_replay_api.wdl_shap_capture import utc


APPLICATION_SHA256 = "7e284758bbefad8f29c9cebac31cfeb4e362c2ce3637b406aa36516e0da6a243"
REGISTRY_SHA256 = "505bd71f3d8a863c25f7e815ef8c3a7e30ad4ed358be03e6b1cdfdc254465707"
MODEL_DIRECTORY = ".runtime/fr42-application-model-control-01"
WORK_DIRECTORY = Path(__file__).resolve().parent.parent / "runtime"
RETAINED_CONTENT = {
    "wdl": "51daaf38238b8dc3512872603a22de334cd17ca8c5d3b003a738035e4f38736c",
    "ou": "f8cb7930e904dffeac909010264906da270b8eecee78c55822ca1ecf62804d05",
    "goals": "a4f3303443a0bc461590ae1752b3a682cb02e486d2e8f4844128a3a387ac9316",
}


def _retained_pin(pin):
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

    return _retained_pin(execution_pin_from_events(snapshot))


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
    _retained_pin(control.resolve(names, "increment-1-v1"))
    return control


def _worker_environment(root, jobs):
    """Give numerical children import/cache paths and numerical thread limits."""
    names = (
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME",
        "LANG", "LC_ALL", "LD_LIBRARY_PATH", "PYTHONPYCACHEPREFIX",
    )
    environment = {name: os.environ[name] for name in names if name in os.environ}
    environment.update({name: "1" for name in (
        "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS",
    )})
    environment["PYTHONPATH"] = os.pathsep.join((
        str(root / "apps/replay-api/src"), str(root.parent / "fyp/src"),
    ))
    environment["PYTHONNOUSERSITE"] = "1"
    environment["NUMBA_CACHE_DIR"] = str(jobs / "numba-cache")
    return environment


class CloudPreviewProcess(PreviewProcess):
    """One cold prediction through the original retained numerical worker."""

    def prepare(self, *args, **kwargs):
        raise RuntimeError("CLOUD_PREVIEW_PREPARATION_UNSUPPORTED")

    def _run(self, evidence, record, started, *, version_pin=None):
        from fyp_replay_api.execution_processing import execution_input

        pin = _retained_pin(version_pin)
        data = execution_input(evidence)
        body = {"input": data, "input_sha256": digest(data), "version_pin": pin,
                "input_revision": evidence.local_data.provider_observed.binding_sha256}
        jobs = WORK_DIRECTORY / "preview/jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        environment = _worker_environment(self.root, jobs.parent)
        self._folder = tempfile.TemporaryDirectory(prefix="preview-", dir=jobs)
        directory = Path(self._folder.name).resolve()
        if directory.parent != jobs.resolve():
            raise ValueError("INVALID_JOB_DIRECTORY")
        target = directory / "input.json"
        target.write_text(json.dumps(body, allow_nan=False), encoding="utf-8")
        with self.lock:
            if self._closed:
                raise RuntimeError("PREVIEW_RUNTIME_CLOSED")
            self.child = subprocess.Popen(
                [sys.executable, "-B", "-m", "fyp_replay_api.preview_worker", str(target)],
                cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            child = self.child
            self._record = record
        stdout, stderr = child.communicate(timeout=120)
        if child.poll() is None:
            raise RuntimeError("PREVIEW_EXIT_NOT_CONFIRMED")
        self._release(child, record)
        record["worker_diagnostic"] = stderr[-16000:]
        if record["cleanup_errors"] or child.returncode or len(stdout) > 1_000_000:
            raise RuntimeError("PREVIEW_CHILD_FAILED")
        result = strict_json(stdout)
        if (result["input_revision"] != body["input_revision"]
                or any(result.get(key) != value for key, value in pin_result_association(pin).items())):
            raise RuntimeError("PREVIEW_BINDING_MISMATCH")
        verify_execution_result(pin, result)
        record.update(
            elapsed_seconds=time.monotonic() - started, thread_limit=1,
            input_revision=body["input_revision"], loading=result["loading"],
            threadpools=result["threadpools"], fit_calls=result["fit_calls"],
            transforms={task: item.get("transforms") for task, item in result["tasks"].items()},
            output_validation={task: "passed" if item["status"] == "computed" else "unavailable"
                               for task, item in result["tasks"].items()},
            task_states={task: item["status"] for task, item in result["tasks"].items()},
        )
        return result


class CloudSavedShapProcess(SavedShapProcess):
    """Original SHAP worker with a portable interpreter and retained-only pin."""

    def _run(self, request, record, started, *, version_pin=None):
        record.update(actions=[], parent_pid=os.getpid(), started_at_utc=utc())
        binding = validate_request(request)
        pin = _retained_pin(version_pin)
        require(pin == request["version_pin"], "SHAP_REQUEST_BINDING_MISMATCH")
        require(Path(request["root"]).resolve() == self.root, "SHAP_RUNTIME_NAMESPACE_MISMATCH")
        jobs = WORK_DIRECTORY / "saved-shap/jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        environment = _worker_environment(self.root, jobs.parent)
        self._folder = tempfile.TemporaryDirectory(prefix="owned-saved-shap-", dir=jobs)
        directory = Path(self._folder.name).resolve()
        require(directory.parent == jobs.resolve(), "INVALID_SHAP_JOB_DIRECTORY")
        target = directory / "request.json"
        target.write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        with self.lock:
            if self._closed:
                raise RuntimeError("PREVIEW_RUNTIME_CLOSED")
            self.child = subprocess.Popen(
                [sys.executable, "-B", "-m", "fyp_replay_api.saved_shap_worker", str(target)],
                cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            child = self.child
            self._record = record
        record["actions"].append(dict(at_utc=utc(), action="spawn_owned_child",
                                      root_pid=child.pid, parent_pid=os.getpid()))
        stdout, stderr = child.communicate(timeout=120)
        require(child.poll() is not None, "PREVIEW_EXIT_NOT_CONFIRMED")
        record.update(exit_code=child.returncode, worker_diagnostic=stderr[-16000:])
        self._release(child, record)
        require(not record["cleanup_errors"], "SHAP_CLEANUP_FAILED")
        require(child.returncode == 0 and len(stdout) <= 1_000_000, "SAVED_SHAP_CHILD_FAILED")
        result = strict_json(stdout)
        require(result["schema_version"] == "saved-shap-worker-v1"
                and result["request_sha256"] == digest(request), "SHAP_WORKER_BINDING_MISMATCH")
        require(result["worker_parent_pid"] == child.pid
                or (result["worker_pid"] == child.pid and result["worker_parent_pid"] == os.getpid()),
                "SHAP_WORKER_LINEAGE_MISMATCH")
        if result["state"] == "unavailable":
            code = result.get("reason_code")
            require(isinstance(code, str) and re.fullmatch("[A-Z][A-Z0-9_]{0,95}", code),
                    "SHAP_WORKER_BINDING_MISMATCH")
            raise Unavailable(code)
        require(result["state"] == "completed" and result["binding"] == binding,
                "SHAP_WORKER_BINDING_MISMATCH")
        validate_explanation(result["explanation"], request["record"], request["task"],
                             binding["background_sha256"])
        record.update(worker_pid=result["worker_pid"], worker_parent_pid=result["worker_parent_pid"],
                      lineage_confirmed=True, thread_limit=1,
                      model_load_attempts=result["model_load_attempts"], shap_calls=result["shap_calls"])
        return result

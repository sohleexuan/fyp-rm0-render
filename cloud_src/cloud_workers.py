"""Portable launchers for the three fixed retained model components.

The application supplies the packaged development root beside the original
``fyp`` source tree. Numerical work remains in the original worker modules,
with their authenticated artifact loader and complete execution bindings.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from fyp_replay_api.controlled_models import digest, pin_result_association, verify_execution_result
from fyp_replay_api.retained_model_control import build_retained_control, verify_retained_pin
from fyp_replay_api.preview_process import PreviewProcess
from fyp_replay_api.saved_shap_process import SavedShapProcess
from fyp_replay_api.saved_shap_binding import (
    Unavailable, require, strict_json, validate_explanation, validate_request,
)
from fyp_replay_api.wdl_shap_capture import utc


WORK_DIRECTORY = Path(__file__).resolve().parent.parent / "runtime"


def _worker_interpreter():
    configured = os.environ.get('FYP_CLOUD_WORKER_PYTHON')
    if configured is None:
        return sys.executable
    path = Path(configured)
    if not path.is_absolute() or not path.is_file():
        raise ValueError('CLOUD_WORKER_PYTHON_INVALID')
    return str(path)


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

    def __init__(self, root, *, work_directory=WORK_DIRECTORY):
        super().__init__(root)
        self.work_directory = Path(work_directory)
        self.interpreter = _worker_interpreter()

    def prepare(self, *args, **kwargs):
        raise RuntimeError("CLOUD_PREVIEW_PREPARATION_UNSUPPORTED")

    def _run(self, evidence, record, started, *, version_pin=None):
        from fyp_replay_api.execution_processing import execution_binding, execution_input

        pin = verify_retained_pin(version_pin)
        data = execution_input(evidence)
        body = {"input": data, "input_sha256": digest(data), "version_pin": pin,
                "input_revision": execution_binding(evidence)}
        jobs = self.work_directory / "preview/jobs"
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
                [self.interpreter, "-B", "-m", "fyp_replay_api.preview_worker", str(target)],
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

    def __init__(self, root, *, work_directory=WORK_DIRECTORY):
        super().__init__(root)
        self.work_directory = Path(work_directory)
        self.interpreter = _worker_interpreter()

    def _run(self, request, record, started, *, version_pin=None):
        record.update(actions=[], parent_pid=os.getpid(), started_at_utc=utc())
        binding = validate_request(request)
        pin = verify_retained_pin(version_pin)
        require(pin == request["version_pin"], "SHAP_REQUEST_BINDING_MISMATCH")
        require(Path(request["root"]).resolve() == self.root, "SHAP_RUNTIME_NAMESPACE_MISMATCH")
        jobs = self.work_directory / "saved-shap/jobs"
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
                [self.interpreter, "-B", "-m", "fyp_replay_api.saved_shap_worker", str(target)],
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

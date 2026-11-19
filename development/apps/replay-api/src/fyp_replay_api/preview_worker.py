"""One server-created JSON input, one authenticated model set, no provider I/O."""
from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
from contextlib import contextmanager,ExitStack
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace


@dataclass(frozen=True)
class ExecutionInput:
    fixture_id: str
    information_cutoff_utc: datetime
    kickoff_at_utc: datetime
    feature_names: tuple
    feature_values: tuple
    candidate_sha256: str

    @property
    def feature_map(self): return dict(zip(self.feature_names,self.feature_values,strict=True))
    @property
    def fixture(self): return SimpleNamespace(kickoff_at_utc=self.kickoff_at_utc)


def timestamp(value):
    if value is None:return None
    if not isinstance(value,str):raise ValueError('Invalid timestamp')
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset()!=timedelta(0):raise ValueError('UTC required')
    return parsed.astimezone(timezone.utc)


def utc_now():return datetime.now(timezone.utc)


def runtime_boundary(pin):
    """Fixed server authority, never supplied by the JSON request/environment."""
    from contextlib import contextmanager
    @contextmanager
    def boundary():
        if pin is None or not any('training' in v['content'] for v in pin['tasks'].values()):yield None;return
        from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy,require
        from .candidate_runtime_sources import captured_sources
        policy=configured_policy();require(type(policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
        content,buffers,_=policy.startup(pin)
        with captured_sources(content,buffers,policy.roots):yield policy
    return boundary()


def main():
    with Path(sys.argv[1]).open(encoding='utf-8') as source:request=json.load(source)
    if request.get('schema_version')=='preview-prepare-v1':
        pin=validate_prepare(request)
        with runtime_boundary(pin) as policy:return execute_prepared(request,pin,policy,Path(sys.argv[1]),sys.stdin.buffer)
    pin=request.get('version_pin')
    with runtime_boundary(pin) as policy:return execute(request,pin,policy)


def scientific_tools():
    """Original guarded worker dependencies; never imported by module import."""
    from unittest.mock import patch
    from threadpoolctl import threadpool_limits, threadpool_info
    from sklearn.linear_model import LogisticRegression, PoissonRegressor
    from sklearn.preprocessing import StandardScaler
    from sklearn.calibration import CalibratedClassifierCV
    from epl_models.preprocessing import ModelPreprocessor
    from epl_prediction.prospective_contracts import SNAPSHOT_FEATURES, _number
    from .model_runtime import load_diagnostic_runtime
    from .controlled_models import digest
    from .execution_processing import capture_processing
    from .controlled_models import pin_result_association
    return SimpleNamespace(patch=patch,threadpool_limits=threadpool_limits,threadpool_info=threadpool_info,
        fit_classes=((ModelPreprocessor,('fit','fit_transform')),(StandardScaler,('fit','fit_transform')),
            (LogisticRegression,('fit',)),(PoissonRegressor,('fit',)),(CalibratedClassifierCV,('fit',))),
        feature_names=SNAPSHOT_FEATURES,number=_number,load=load_diagnostic_runtime,digest=digest,
        capture_processing=capture_processing,pin_result_association=pin_result_association)


def execution_snapshot(request,tools):
    if tools.digest(request['input']) != request['input_sha256']: raise ValueError('INPUT_BINDING_MISMATCH')
    data=request['input']
    if tuple(data['feature_names']) != tools.feature_names or len(data['feature_values'])!=27: raise ValueError('INVALID_COLUMNS')
    if not all(v is None or tools.number(v) for v in data['feature_values']): raise ValueError('INVALID_VALUES')
    return ExecutionInput(data['fixture_id'],timestamp(data['input_cutoff_utc']),timestamp(data['kickoff_at_utc']),
        tuple(data['feature_names']),tuple(data['feature_values']),data['candidate_sha256'])


@contextmanager
def loaded_runtime(tools,pin,policy):
    """Hold the SAME original loader, fit guards and thread limit until run ends."""
    root=Path(__file__).resolve().parents[4]
    with tools.threadpool_limits(limits=1):
        def forbidden(*args,**kwargs): raise RuntimeError('FIT_FORBIDDEN')
        with ExitStack() as guards:
            fitted=[guards.enter_context(tools.patch.object(cls,method,side_effect=forbidden))
                for cls,methods in tools.fit_classes for method in methods]
            if policy is None:runtime,loading=tools.load(root.parent/'fyp',version_pin=pin)
            else:runtime,loading=tools.load(root.parent/'fyp',version_pin=pin,candidate_policy=policy)
            if any(guard.call_count for guard in fitted): raise RuntimeError('FIT_FORBIDDEN')
            held=SimpleNamespace(runtime=runtime,loading=loading,threadpools=None)
            yield held
            if any(guard.call_count for guard in fitted): raise RuntimeError('FIT_FORBIDDEN')
        held.threadpools=checked_threadpools(tools)


def checked_threadpools(tools):
    pools=[{'user_api':p['user_api'],'num_threads':p['num_threads']} for p in tools.threadpool_info()]
    if not all(p['num_threads']==1 for p in pools): raise RuntimeError('THREAD_LIMIT')
    return pools


def execution_response(request,pin,tools,held,result,*,prepared=False):
    capture=tools.capture_processing(request,result,held.loading,held.runtime.bindings)
    response={**result,'loading':held.loading,'threadpools':held.threadpools,'fit_calls':0,'processing_capture':capture,
        'input_revision':request['input_revision']}
    if pin is not None:
        response.update(tools.pin_result_association(pin))
    if prepared:response.update(job_revision=request['job_revision'],input_sha256=request['input_sha256'])
    return response


def execute(request,pin,policy):
    """Existing cold one-input entry; no stdin/READY protocol is used here."""
    import faulthandler
    faulthandler.dump_traceback_later(30)
    tools=scientific_tools();snapshot=execution_snapshot(request,tools)
    with loaded_runtime(tools,pin,policy) as held:
        started = utc_now()
        result=held.runtime.run(snapshot,clock=utc_now)
    faulthandler.cancel_dump_traceback_later()
    response=execution_response(request,pin,tools,held,result)
    response['started_at_utc'] = started.isoformat()
    print(json.dumps(response,allow_nan=False))


MAX_GO_BYTES=1_000_000
SHA=re.compile(r'^[a-f0-9]{64}$')


def verify_prepared_pin(pin):
    from .controlled_models import verify_pin
    return verify_pin(pin)


def validate_prepare(request):
    if (type(request)is not dict or set(request)!={'schema_version','nonce','version_pin'}
            or request.get('schema_version')!='preview-prepare-v1'
            or type(request.get('nonce'))is not str or SHA.fullmatch(request['nonce'])is None):
        raise ValueError('PREVIEW_PREPARE_INVALID')
    pin=verify_prepared_pin(request['version_pin'])
    if type(pin)is not dict or type(pin.get('pin_sha256'))is not str or SHA.fullmatch(pin['pin_sha256'])is None:
        raise ValueError('PREVIEW_PREPARE_INVALID')
    return pin


def write_ready(request_path,nonce,pin,loading):
    """Only fixed sibling paths in the parent-created private job directory."""
    target=Path(request_path).with_name('ready.json');temporary=target.with_name('ready.json.tmp')
    if target.exists():raise ValueError('PREVIEW_READY_ALREADY_EXISTS')
    ready=dict(schema_version='preview-ready-v1',nonce=nonce,version_pin_sha256=pin['pin_sha256'],
        loading=loading,child_pid=os.getpid())
    created=False
    try:
        with temporary.open('x',encoding='utf-8') as output:
            created=True
            output.write(json.dumps(ready,allow_nan=False));output.flush();os.fsync(output.fileno())
        if target.exists():raise ValueError('PREVIEW_READY_ALREADY_EXISTS')
        os.replace(temporary,target)
    finally:
        if created and temporary.exists():temporary.unlink()
    return ready


def read_go(stream,nonce,pin):
    line=stream.readline(MAX_GO_BYTES+1)
    if not line or len(line)>MAX_GO_BYTES:raise ValueError('PREVIEW_GO_INVALID')
    # communicate(input=one_line) closes stdin. Never run while a second command
    # could follow; a duplicate, extra line or unfinished input is not executable.
    if stream.read(1)!=b'':raise ValueError('PREVIEW_GO_NOT_SINGLE_USE')
    def unique(pairs):
        value={}
        for key,item in pairs:
            if key in value:raise ValueError('PREVIEW_GO_INVALID')
            value[key]=item
        return value
    try:
        go=json.loads(line.decode('utf-8'),object_pairs_hook=unique,
            parse_constant=lambda _:(_ for _ in ()).throw(ValueError('PREVIEW_GO_INVALID')))
    except (UnicodeError,ValueError):raise ValueError('PREVIEW_GO_INVALID') from None
    if (type(go)is not dict or set(go)!={'schema_version','nonce','request'}
            or go['schema_version']!='preview-go-v1' or go['nonce']!=nonce):raise ValueError('PREVIEW_GO_INVALID')
    request=go['request']
    required={'input','input_sha256','input_revision','job_revision'}
    if type(request)is not dict or set(request)not in (required,required|{'version_pin'}):raise ValueError('PREVIEW_GO_INVALID')
    if any(type(request[k])is not str or SHA.fullmatch(request[k])is None for k in ('input_sha256','input_revision','job_revision')):
        raise ValueError('PREVIEW_GO_INVALID')
    if 'version_pin'in request:
        supplied=verify_prepared_pin(request['version_pin'])
        if json.dumps(supplied,sort_keys=True,separators=(',',':'),allow_nan=False)!=json.dumps(pin,sort_keys=True,separators=(',',':'),allow_nan=False):
            raise ValueError('PREVIEW_GO_PIN_MISMATCH')
    return request


def execute_prepared(prepare,pin,policy,request_path,stream):
    """One authentic load, READY, one final GO input, original run, then exit."""
    import faulthandler
    faulthandler.dump_traceback_later(30)
    try:
        # Also validate direct internal calls; main keeps runtime_boundary around
        # this entire load/READY/wait/run lifetime.
        checked=validate_prepare(prepare)
        if checked!=pin:raise ValueError('PREVIEW_PREPARE_INVALID')
        tools=scientific_tools()
        with loaded_runtime(tools,pin,policy) as held:
            checked_threadpools(tools)
            write_ready(request_path,prepare['nonce'],pin,held.loading)
            faulthandler.cancel_dump_traceback_later()
            request=read_go(stream,prepare['nonce'],pin)
            faulthandler.dump_traceback_later(30)
            snapshot=execution_snapshot(request,tools)
            started = utc_now()
            result=held.runtime.run(snapshot,clock=utc_now)
        response=execution_response(request,pin,tools,held,result,prepared=True)
        response['started_at_utc'] = started.isoformat()
        print(json.dumps(response,allow_nan=False))
    finally:
        faulthandler.cancel_dump_traceback_later()


if __name__=='__main__': main()

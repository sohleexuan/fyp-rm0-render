"""Captured local source imports and fitted-state execution guard; no web imports."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
import _pickle
import importlib.abc
import importlib.util
import importlib.machinery
import io
from pathlib import Path
import sys
from types import BuiltinMethodType,MethodWrapperType,FunctionType,MethodType

from .candidate_runtime_policy import require,MODULES,CRITICAL_MODULES,MODULE_SOURCES,safe_path,RuntimePolicyError
from .candidate_runtime_initialization import InitializationCheck,InitializationState,CODE as INITIALIZATION_CODE

FITTING_ENTRYPOINTS=frozenset(('fit','fit_transform','_fit','partial_fit','fit_predict','calibrate',
    '_fit_one','_fit_transform_one','_fit_classifier_calibrator_pair','_fit_calibrator','_sigmoid_calibration'))
_PICKLE_SERIALIZERS=(_pickle.dump,_pickle.dumps,_pickle.Pickler.dump)
_OPERATION_DENIALS=ContextVar('wdl_runtime_operation_denials',default=())
_INITIALIZATION_STATE=ContextVar('wdl_runtime_dependency_initialization',default=None)


def pickle_serialization_call(call):
    # C-bound Pickler.dump has __module__=None. Its verified owner identity
    # survives aliases/partials; unbound descriptors use exact callable identity.
    for _ in range(16):
        if isinstance(call,partial):call=call.func;continue
        if any(call is known for known in _PICKLE_SERIALIZERS):return True
        if isinstance(call,(BuiltinMethodType,MethodWrapperType)):
            owner=call.__self__
            if isinstance(owner,partial) and call.__name__=='__call__':call=owner.func;continue
            return isinstance(owner,_pickle.Pickler) and call.__name__=='dump'
        return False
    return True  # Unsupported excessive wrapper depth fails closed.


def deny_operation():
    for flag in _OPERATION_DENIALS.get():flag[0]=True
    require(False,'WDL_RUNTIME_FITTING_OR_SERIALIZATION_FORBIDDEN')


def forbidden_code(code):
    return code.co_name in FITTING_ENTRYPOINTS or (
        code.co_name in ('dump','dumps') and ('joblib' in code.co_filename or 'pickle' in code.co_filename))


def forbidden_call(call):
    if pickle_serialization_call(call):return True
    for _ in range(16):
        if isinstance(call,partial):call=call.func;continue
        if isinstance(call,(BuiltinMethodType,MethodWrapperType)) and isinstance(call.__self__,partial) and call.__name__=='__call__':call=call.__self__.func;continue
        if isinstance(call,MethodType):call=call.__func__
        return isinstance(call,FunctionType) and forbidden_code(call.__code__)
    return True


def start_call_monitor(callback):
    # A partial(C_callable) can omit the inner c_call profile event. CPython 3.12
    # CALL monitoring exposes the actual wrapper before it runs. Own only a free
    # tool slot; never replace another debugger/coverage/profiler's registration.
    monitoring=getattr(sys,'monitoring',None)
    require(monitoring is not None,'WDL_RUNTIME_OPERATION_MONITOR_UNAVAILABLE')
    for tool in (5,4):
        if monitoring.get_tool(tool) is not None or monitoring.get_events(tool):continue
        try:monitoring.use_tool_id(tool,'fyp-wdl-operation-guard')
        except ValueError:continue  # Another owner won the bounded slot race.
        try:
            monitoring.register_callback(tool,monitoring.events.CALL,callback)
            monitoring.set_events(tool,monitoring.events.CALL)
        except BaseException:
            stop_call_monitor(tool);raise
        return tool
    require(False,'WDL_RUNTIME_OPERATION_MONITOR_UNAVAILABLE')


def stop_call_monitor(tool):
    if tool is None:return
    monitoring=sys.monitoring
    try:monitoring.set_events(tool,0)
    finally:
        try:monitoring.register_callback(tool,monitoring.events.CALL,None)
        finally:monitoring.free_tool_id(tool)


class CapturedLoader(importlib.abc.Loader):
    def __init__(self,path,raw,initialization=None):self.path=path;self.raw=raw;self.initialization=initialization;self.six_receipt=None
    def create_module(self,spec):return None
    def exec_module(self,module):
        module.__file__=self.path
        if vars(module).get('__name__')=='six':
            require(self.initialization is not None,INITIALIZATION_CODE)
            try:
                before=self.initialization.before_six(module,self.path,self.raw)
                exec(compile(self.raw,self.path,'exec'),module.__dict__)
                self.initialization.after_six(module,self,self.path,self.raw,before)
            except BaseException:
                self.initialization.state.invalid=True;raise
            return
        exec(compile(self.raw,self.path,'exec'),module.__dict__)


def dependency_path(value,roots,*,directory=False):
    require(type(value) is str and bool(value) and '\x00' not in value,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
    path=Path(value)
    require(path.is_absolute() and '..' not in path.parts,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
    root=safe_path(roots.runtime/'Lib/site-packages');path=safe_path(path)
    require(path.is_relative_to(root) and (path.is_dir() if directory else path.is_file()),'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
    return path


def verify_namespace(spec,roots):
    # Raw PathFinder namespace specs have no loader/origin. Ordinary modules or
    # arbitrary finder objects cannot obtain this exception by using origin=None.
    require(type(spec) is importlib.machinery.ModuleSpec and spec.loader is None and spec.origin is None
        and spec.has_location is False and spec.submodule_search_locations is not None,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
    locations=[]
    try:
        for location in spec.submodule_search_locations:
            require(len(locations)<64,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH');locations.append(location)
        require(bool(locations),'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
        for location in locations:dependency_path(location,roots,directory=True)
    except RuntimePolicyError:raise
    except (TypeError,OSError,ValueError):
        require(False,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')


class CapturedFinder(importlib.abc.MetaPathFinder):
    def __init__(self,buffers,roots,initialization=None):self.buffers=buffers;self.roots=roots;self.initialization=initialization
    def find_spec(self,fullname,path=None,target=None):
        if fullname=='six':
            require(self.initialization is not None,INITIALIZATION_CODE)
            try:p,raw=self.initialization.source()
            except BaseException:
                self.initialization.state.invalid=True;raise
            return importlib.util.spec_from_loader(fullname,CapturedLoader(str(p),raw,self.initialization),origin=str(p))
        if fullname in MODULE_SOURCES:
            p=self.roots.runtime/MODULE_SOURCES[fullname];key=str(p.absolute())
            require(key in self.buffers,'WDL_RUNTIME_UNPINNED_IMPORT')
            spec=importlib.util.spec_from_loader(fullname,CapturedLoader(key,self.buffers[key]),origin=key,is_package=p.name=='__init__.py')
            if p.name=='__init__.py':spec.submodule_search_locations=[str(p.parent)]
            return spec
        if fullname.split('.')[0] in MODULES[:7]:
            # Check dependency location BEFORE its normal loader executes. Native
            # and transitive byte acceptance remains a separate qualification.
            spec=importlib.machinery.PathFinder.find_spec(fullname,path)
            if spec is None:
                # Terminal absence, not an origin violation. Optional imports
                # may catch ImportError; required imports still fail. Never
                # return None and let a later finder execute unverified code.
                raise ModuleNotFoundError(f'No module named {fullname!r}',name=fullname)
            require(type(spec) is importlib.machinery.ModuleSpec,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
            if spec.origin is None:
                verify_namespace(spec,self.roots);return spec
            dependency_path(spec.origin,self.roots)
            return spec
        if fullname.split('.')[0] in ('epl_models','epl_pipeline','epl_prediction'):base=self.roots.original/'src'
        elif fullname.startswith('fyp_replay_api.'):base=self.roots.development/'apps/replay-api/src'
        else:return None
        relative=Path(*fullname.split('.'))
        for p in (base/relative.with_suffix('.py'),base/relative/'__init__.py'):
            key=str(p.absolute())
            if key in self.buffers:
                spec=importlib.util.spec_from_loader(fullname,CapturedLoader(key,self.buffers[key]),origin=key,is_package=p.name=='__init__.py')
                if p.name=='__init__.py':spec.submodule_search_locations=[str(p.parent)]
                return spec
        require(False,'WDL_RUNTIME_UNPINNED_IMPORT')


def check_origins(content,roots):
    for name in MODULES:
        module=sys.modules.get(name)
        if module is not None:
            require(Path(getattr(module,'__file__','')).absolute()==roots.runtime/content['runtime']['module_origins'][name],
                'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')


def verify_preloaded(content,buffers,roots):
    # A preloaded scientific local module must already be from these exact buffers.
    for name,module in list(sys.modules.items()):
        if name.split('.')[0] in ('epl_models','epl_pipeline','epl_prediction') or name in CRITICAL_MODULES:
            loader=getattr(module,'__loader__',None);key=str(Path(getattr(module,'__file__','')).absolute())
            require(isinstance(loader,CapturedLoader) and key in buffers and loader.raw==buffers[key],'WDL_RUNTIME_PRELOADED_SOURCE')
        elif name=='fyp_replay_api' or name.startswith('fyp_replay_api.'):
            relative=Path('fyp_replay_api/__init__.py') if name=='fyp_replay_api' else Path(*name.split('.')).with_suffix('.py')
            expected=roots.development/'apps/replay-api/src'/relative
            if str(expected.absolute()) in buffers:
                require(Path(getattr(module,'__file__','')).absolute()==expected.absolute(),'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
    check_origins(content,roots)


@contextmanager
def captured_sources(content,buffers,roots):
    state=_INITIALIZATION_STATE.get() or InitializationState()
    try:
        verify_preloaded(content,buffers,roots)
        initialization=InitializationCheck(content,buffers,roots,CapturedLoader,state)
    except BaseException:
        state.invalid=True;raise
    state_token=_INITIALIZATION_STATE.set(state)
    finder=CapturedFinder(buffers,roots,initialization)
    original_open=Path.open;previous_profile=sys.getprofile();denied=[False]
    def opened(path,mode='r',*args,**kwargs):
        key=str(path.absolute())
        if key not in buffers:return original_open(path,mode,*args,**kwargs)
        require(mode in ('r','rb'),'WDL_RUNTIME_SOURCE_WRITE_FORBIDDEN')
        raw=buffers[key]
        return io.BytesIO(raw) if mode=='rb' else io.StringIO(raw.decode(kwargs.get('encoding') or 'utf-8'))
    def profile(frame,event,arg):
        code=frame.f_code
        forbidden=event=='call' and forbidden_code(code)
        forbidden=forbidden or (event=='c_call' and pickle_serialization_call(arg))
        if forbidden:
            # A denial in an inner context also invalidates each enclosing one,
            # even if its exception is caught before the outer profile sees it.
            deny_operation()
        if previous_profile is not None:previous_profile(frame,event,arg)
    def before_call(code,offset,call,arg0):
        # This remains active even when a caught profile exception caused CPython
        # to clear sys.setprofile; a second forbidden body must not run either.
        if _OPERATION_DENIALS.get() and forbidden_call(call):deny_operation()
    parents=_OPERATION_DENIALS.get();token=_OPERATION_DENIALS.set((*parents,denied));installed=False;monitor=None;removed=False
    try:
        if not parents:monitor=start_call_monitor(before_call)
        sys.meta_path.insert(0,finder);installed=True
        Path.open=opened;sys.setprofile(profile)
        yield initialization.report
        require(not denied[0],'WDL_RUNTIME_FITTING_OR_SERIALIZATION_FORBIDDEN')
        check_origins(content,roots)
    finally:
        try:sys.setprofile(previous_profile)
        finally:
            try:
                stop_call_monitor(monitor)
            finally:
                Path.open=original_open
                try:
                    if installed:
                        positions=[i for i,obj in enumerate(sys.meta_path) if obj is finder]
                        if len(positions)==1:del sys.meta_path[positions[0]];removed=True
                finally:
                    try:
                        active_error=sys.exc_info()[0] is not None
                        try:report=initialization.finish(finder,removed or not installed)
                        except BaseException:
                            state.invalid=True
                            initialization.report.update(schema_version='runtime-initialization-hooks-v1',guard_hooks_restored=None,
                                meta_path_unchanged=None,hook_difference=None,dependency_initialization=dict(authenticated=False,source=None,source_sha256=None),
                                admitted=False,reason=INITIALIZATION_CODE,observation_error='HookObservationFailed')
                            if not active_error:raise
                            report=initialization.report
                        if not report['admitted'] and not active_error:require(False,INITIALIZATION_CODE)
                    finally:
                        _OPERATION_DENIALS.reset(token);_INITIALIZATION_STATE.reset(state_token)

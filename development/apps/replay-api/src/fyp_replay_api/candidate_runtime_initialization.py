"""One authenticated six initialization, with truthful separate hook deltas.

No class-name allowlist, imports of six/science, source discovery or hook repair.
Trust comes from qualified captured bytes and the objects their loader created.
"""
import hashlib
from pathlib import Path
import sys
from types import CodeType,FunctionType,ModuleType

from .candidate_runtime_policy import require,safe_path

SIX_SOURCE='runtime/Lib/site-packages/six.py'
CODE='WDL_RUNTIME_DEPENDENCY_INITIALIZATION_UNVERIFIED'


def snapshot():
    return (sys.getprofile(),Path.open,tuple(sys.meta_path),
        tuple((sys.monitoring.get_tool(i),sys.monitoring.get_events(i)) for i in range(6)))


def same_objects(left,right):
    return len(left)==len(right) and all(a is b for a,b in zip(left,right))


def codes(code):
    yield code
    for child in code.co_consts:
        if type(child) is CodeType:yield from codes(child)


def delta(before,after):
    """Identity-only comparison, including multiplicity; never finder equality."""
    old,new=before[2],after[2];objects=[]
    def token(value):
        for i,obj in enumerate(objects):
            if value is obj:return i
        objects.append(value);return len(objects)-1
    left=[token(v) for v in old];right=[token(v) for v in new]
    added=[];removed=[];remaining=list(left)
    for pos,t in enumerate(right):
        if t in remaining:remaining.remove(t)
        else:added.append(dict(identity=t,position=pos))
    remaining=list(right)
    for pos,t in enumerate(left):
        if t in remaining:remaining.remove(t)
        else:removed.append(dict(identity=t,position=pos))
    def retained(values,available):
        remaining=list(available);result=[]
        for t in values:
            if t in remaining:remaining.remove(t);result.append(t)
        return result
    return dict(meta_path_unchanged=same_objects(old,new),before_count=len(old),after_count=len(new),
        added=added,removed=removed,retained_order_changed=retained(left,right)!=retained(right,left),
        profile_changed=before[0] is not after[0],path_open_changed=before[1] is not after[1],
        monitoring_changed=before[3]!=after[3])


class InitializationState:
    def __init__(self):self.invalid=False


class SixReceipt:
    """Private process-local object identities, produced only after captured exec."""
    def __init__(self,module,loader,state,path,raw):
        namespace=vars(module);cls=namespace.get('_SixMetaPathImporter');obj=namespace.get('_importer')
        require(type(cls) is type and type(obj) is cls and sys.modules.get('six') is module,CODE)
        expected={c.co_qualname:c for c in codes(compile(raw,str(path),'exec'))}
        members={k:v for k,v in vars(cls).items() if type(v) is FunctionType}
        require(members and all(fn.__globals__ is namespace and fn.__code__==expected.get(fn.__qualname__)
            for fn in members.values()),CODE)
        require(type(vars(obj).get('known_modules')) is dict and vars(obj).get('name')=='six',CODE)
        self.module,self.cls,self.obj,self.loader,self.state=module,cls,obj,loader,state
        self.path,self.raw=path,raw
        self.members={k:(fn,fn.__code__) for k,fn in members.items()}
        self.class_entries=tuple(vars(cls).items());self.object_entries=tuple(vars(obj).items())
        self.known=vars(obj)['known_modules'];self.entries=tuple(self.known.items())

    def matches(self,module,loader):
        ns=vars(module);obj=self.obj
        return (module is self.module and loader is self.loader and ns.get('_SixMetaPathImporter') is self.cls
            and ns.get('_importer') is obj and type(obj) is self.cls and vars(obj).get('name')=='six'
            and same_objects(tuple(vars(self.cls)),tuple(k for k,_ in self.class_entries))
            and all(vars(self.cls).get(k) is value for k,value in self.class_entries)
            and same_objects(tuple(vars(obj)),tuple(k for k,_ in self.object_entries))
            and all(vars(obj).get(k) is value for k,value in self.object_entries)
            and vars(obj).get('known_modules') is self.known
            and same_objects(tuple(self.known),tuple(k for k,_ in self.entries))
            and all(self.known.get(k) is value for k,value in self.entries)
            and {k for k,v in vars(self.cls).items() if type(v) is FunctionType}==set(self.members)
            and all(vars(self.cls).get(k) is fn and fn.__code__ is code and fn.__globals__ is ns
                for k,(fn,code) in self.members.items()))


class InitializationCheck:
    def __init__(self,content,buffers,roots,loader_type,state):
        self.content,self.buffers,self.roots,self.loader_type,self.state=content,buffers,roots,loader_type,state
        self.before=snapshot();self.in_progress=False;self.receipt_before=self.current_receipt()
        self.report={}

    def source(self,path=None,raw=None):
        expected_path=self.roots.runtime/'Lib/site-packages/six.py'
        require(path is None or Path(path).absolute()==expected_path.absolute(),CODE)
        safe_path(expected_path)
        captured=self.buffers.get(str(expected_path.absolute()))
        expected=self.content.get('sources',{}).get(SIX_SOURCE)
        require(type(captured) is bytes and type(expected) is str and len(expected)==64
            and hashlib.sha256(captured).hexdigest()==expected and (raw is None or raw==captured),CODE)
        return expected_path.absolute(),captured

    def current_receipt(self):
        module=sys.modules.get('six')
        if module is None:return None
        require(type(module) is ModuleType,CODE)
        ns=vars(module);loader=ns.get('__loader__')
        require(type(loader) is self.loader_type and type(ns.get('__file__')) is str and type(loader.raw) is bytes,CODE)
        path,raw=self.source(ns.get('__file__'),getattr(loader,'raw',None))
        receipt=getattr(loader,'six_receipt',None)
        require(type(receipt) is SixReceipt and not receipt.state.invalid and receipt.path==path and receipt.raw==raw
            and receipt.matches(module,loader) and sum(x is receipt.obj for x in sys.meta_path)==1,CODE)
        return receipt

    def before_six(self,module,path,raw):
        self.source(path,raw)
        require(type(module) is ModuleType and vars(module).get('__name__')=='six'
            and sys.modules.get('six') is module and '_importer' not in vars(module)
            and not self.in_progress and self.receipt_before is None,CODE)
        # The inspected six source deletes such a pre-existing object on reload.
        # Reject BEFORE exec; this is conservative rejection, never name-based trust.
        require(not any(type(x).__name__=='_SixMetaPathImporter' for x in sys.meta_path),CODE)
        self.in_progress=True;return tuple(sys.meta_path)

    def after_six(self,module,loader,path,raw,before):
        receipt=SixReceipt(module,loader,self.state,Path(path).absolute(),raw)
        require(same_objects(tuple(sys.meta_path),(*before,receipt.obj)),CODE)
        loader.six_receipt=receipt;self.in_progress=False

    def finish(self,finder,own_removed):
        after=snapshot();changes=delta(self.before,after)
        guard_restored=(own_removed and not any(x is finder for x in after[2]) and
            not changes['profile_changed'] and not changes['path_open_changed'] and not changes['monitoring_changed'])
        authenticated=False;reason=None
        try:
            receipt=self.current_receipt()
            if changes['meta_path_unchanged']:
                require(receipt is self.receipt_before,CODE)
            else:
                require(receipt is not None and self.receipt_before is None and receipt.state is self.state
                    and same_objects(after[2],(*self.before[2],receipt.obj)),CODE)
                authenticated=True
            require(not self.in_progress and guard_restored and not self.state.invalid,CODE)
        except (ValueError,TypeError,KeyError,AttributeError,OSError):
            self.state.invalid=True;reason=CODE
        self.report.update(schema_version='runtime-initialization-hooks-v1',guard_hooks_restored=guard_restored,
            meta_path_unchanged=changes['meta_path_unchanged'],hook_difference=changes,
            dependency_initialization=dict(authenticated=authenticated,
                source=SIX_SOURCE if authenticated else None,
                source_sha256=hashlib.sha256(receipt.raw).hexdigest() if authenticated else None),
            admitted=reason is None,reason=reason)
        return self.report

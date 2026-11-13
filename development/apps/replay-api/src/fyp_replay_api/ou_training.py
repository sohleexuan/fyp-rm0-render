"""O/U-specific hooks into the corrected shared WDL job coordination machinery."""
from .wdl_training import TrainingService,TrainingStore
from .ou_training_contract import capture_plan,FILES
from .ou_training_adapter import verify_outputs


class OuTrainingService(TrainingService):
    task='ou'
    files=FILES
    def start(self,value,administrator):
        from .task_training_policy import assert_request
        assert_request(self.plan().spec,value,self.store)
        return super().start(value,administrator)
    def _capture(self,plan):return capture_plan(plan)
    def _verify(self,spec,stage,job_id):return verify_outputs(spec,stage,job_id)
    def status(self):
        value=super().status();value['admission_scope']='shared_wdl_ou_store_v1';return value


def configured_ou_training_service(plan,directory,root,*,enabled=False,execution_authorized=False):
    factory=None
    if enabled and execution_authorized:
        from .ou_training_process import OuTrainingProcess
        factory=lambda:OuTrainingProcess(root,enabled=True,authorized=True)
    # Retain the existing filename/schema, and one shared active-job admission scope.
    return OuTrainingService(lambda:plan,enabled=enabled,execution_authorized=execution_authorized,
        store=TrainingStore(directory) if directory is not None else None,runner_factory=factory)

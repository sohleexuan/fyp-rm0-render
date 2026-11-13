"""Task-specific worker selection; inherit the unchanged owned-child boundary."""
from .wdl_training_process import TrainingProcess


class OuTrainingProcess(TrainingProcess):
    worker_module='fyp_replay_api.ou_training_worker'
    guard_prefix='FYP_OU_TRAINING'

"""Task-specific worker; the existing owned-child and 120-second boundary is shared."""
from .wdl_training_process import TrainingProcess


class PoissonTrainingProcess(TrainingProcess):
    worker_module='fyp_replay_api.poisson_training_worker'
    guard_prefix='FYP_POISSON_TRAINING'

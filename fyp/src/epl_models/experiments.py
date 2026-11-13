"""Only three development references; no candidate training or model selection."""

import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
from .git_metadata import head_commit, working_tree_dirty

import numpy as np
import pandas as pd
from sklearn.pipeline import Pipeline
from threadpoolctl import threadpool_limits

from .baselines import FrequencyBaseline, MeanGoalBaseline
from .data import load_development
from .features import ROOT
from .metrics import classification_metrics,goal_metrics
from .poisson import score_distribution
from .preprocessing import ModelPreprocessor
from .splits import require_development,development_folds,FOLDS,TRAIN_SEASONS


def _digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_protocol():
    config=json.loads((ROOT/'config/experiments/increment2-v1.json').read_text(encoding='utf-8'))
    expected=[{'train':list(f),'evaluation':list(e)} for f,e in FOLDS]
    if config['folds']!=expected or config['splits']['train']!=list(TRAIN_SEASONS):
        raise ValueError('Frozen development folds changed')
    if config['seed']!=42 or config['threads']!=1 or config['baselines']['frequency_laplace_alpha']!=1 or config['baselines']['zero_mean_numerical_floor']!=1e-12:
        raise ValueError('Frozen baseline settings changed')
    if config['wdl_class_order']!=['H','D','A'] or config['ou_class_order']!=[0,1]:
        raise ValueError('Frozen class order changed')
    return config


def _counts(labels):
    return dict(wdl={c:int((labels.result==c).sum()) for c in ['H','D','A']},
                ou={str(c):int((labels.over_2_5==c).sum()) for c in [0,1]})


def run_development(folder,scope='train',expected_per_season=380):
    require_development(scope)
    config=validate_protocol()
    data=load_development(folder,scope=scope,expected_per_season=expected_per_season)
    results=[]
    with threadpool_limits(limits=1):
        for number,(fit,evaluate) in enumerate(development_folds(data.metadata),1):
            xf,xe=data.features.loc[fit],data.features.loc[evaluate]
            yf,ye=data.labels.loc[fit],data.labels.loc[evaluate]
            models={
                'wdl_frequency':Pipeline([('preprocess',ModelPreprocessor()),('baseline',FrequencyBaseline('wdl'))]),
                'ou_frequency':Pipeline([('preprocess',ModelPreprocessor()),('baseline',FrequencyBaseline('ou'))]),
                'mean_goal_poisson':Pipeline([('preprocess',ModelPreprocessor(scale=True)),('baseline',MeanGoalBaseline())])}
            models['wdl_frequency'].fit(xf,yf.result.to_numpy())
            models['ou_frequency'].fit(xf,yf.over_2_5.to_numpy())
            models['mean_goal_poisson'].fit(xf,yf[['home_goals','away_goals']].to_numpy())
            rates=models['mean_goal_poisson'].predict(xe)
            distribution=score_distribution(*rates[0])
            wd=classification_metrics(ye.result,pd.DataFrame(models['wdl_frequency'].predict_proba(xe),index=xe.index,columns=['H','D','A']),order=['H','D','A'],task='wdl')
            ou=classification_metrics(ye.over_2_5,pd.DataFrame(models['ou_frequency'].predict_proba(xe),index=xe.index,columns=[0,1]),order=[0,1],task='ou')
            goals=goal_metrics(ye[['home_goals','away_goals']],pd.DataFrame(rates,index=xe.index,columns=['home_goals','away_goals']))
            derived_wdl=classification_metrics(ye.result,pd.DataFrame(np.tile(distribution['wdl'],(len(xe),1)),index=xe.index,columns=['H','D','A']),order=['H','D','A'],task='wdl')
            derived_ou=classification_metrics(ye.over_2_5,pd.DataFrame(np.tile(distribution['ou'],(len(xe),1)),index=xe.index,columns=[0,1]),order=[0,1],task='ou')
            results.append(dict(fold=number,fit_seasons=list(FOLDS[number-1][0]),evaluation_seasons=list(FOLDS[number-1][1]),
                fit_rows=len(fit),evaluation_rows=len(evaluate),fit_class_counts=_counts(yf),evaluation_class_counts=_counts(ye),
                preprocessing=models['wdl_frequency'].named_steps['preprocess'].summary(),
                goal_preprocessing=models['mean_goal_poisson'].named_steps['preprocess'].summary(),
                missingness={'fit':xf.isna().sum().to_dict(),'evaluation':xe.isna().sum().to_dict()},
                readiness={'fit_ready':int(data.metadata.loc[fit].core_ready.sum()),'evaluation_ready':int(data.metadata.loc[evaluate].core_ready.sum())},
                fitted_baselines={'wdl_probabilities':models['wdl_frequency'].named_steps['baseline'].probabilities_.tolist(),
                                  'ou_probabilities':models['ou_frequency'].named_steps['baseline'].probabilities_.tolist(),
                                  'goal_rates':rates[0].tolist(),
                                  'goal_floor_used':models['mean_goal_poisson'].named_steps['baseline'].floor_used_},
                metrics={'wdl_frequency':wd,'ou_frequency':ou,'mean_goal_poisson':goals,
                         'poisson_derived_wdl':derived_wdl,'poisson_derived_ou':derived_ou},
                poisson_summary={'K':distribution['K'],'tail_mass':distribution['tail_mass']}))
    return dict(scope='train_development_only',feature_set='C',rows=len(data.metadata),folds=results)


def reproducibility_metadata():
    paths=['requirements.lock','config/experiments/increment2-v1.json','config/experiments/feature_sets-v1.json']
    paths += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT/'src/epl_models').glob('*.py'))]
    versions={}
    for line in (ROOT/'requirements.lock').read_text().splitlines():
        if line and not line.startswith('#'):
            name,locked_version=line.split('==')
            installed=version(name)
            if installed!=locked_version: raise ValueError('Installed version differs from lock')
            versions[name]=installed
    if platform.python_version()!='3.12.2': raise ValueError('Research Python differs from frozen runtime')
    return dict(python=platform.python_version(),platform=platform.system(),machine=platform.machine(),
                versions=versions,seed=42,threads=1,dataset_version='increment1-v1',
                code_commit=head_commit(),
                working_tree_dirty=working_tree_dirty(),
                source_and_config_hashes={p:_digest(ROOT/p) for p in paths})

"""Explicit probability and target contracts, independent of estimator sorting."""

import numpy as np
import pandas as pd
from scipy.stats import poisson
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score, mean_poisson_deviance

ORDERS={'wdl':['H','D','A'],'ou':[0,1]}
GOAL_COLUMNS = ['home_goals', 'away_goals']


def _validate_named_inputs(truth, prediction, columns, *, goals=False):
    """Reject semantic mismatches before discarding any pandas metadata."""
    truth_type = pd.DataFrame if goals else pd.Series
    if not isinstance(truth, truth_type) or not isinstance(prediction, pd.DataFrame):
        raise ValueError(f'Expected {truth_type.__name__} truth and DataFrame predictions indexed by match_id; '
                         f'actual {type(truth).__name__}, {type(prediction).__name__}')
    if not truth.index.identical(prediction.index):
        raise ValueError(f'Expected prediction match_id index identical to truth {truth.index!r}; '
                         f'actual {prediction.index!r}')
    for name, frame in [('truth', truth), ('prediction', prediction)]:
        if isinstance(frame, pd.DataFrame) and list(frame.columns) != columns:
            raise ValueError(f'Expected {name} columns in order {columns!r}; actual {list(frame.columns)!r}')
        index = frame.index
        if (isinstance(index, pd.MultiIndex) or index.name != 'match_id'
                or not index.is_unique or len(index) == 0
                or not all(isinstance(value, str) and value.strip() for value in index)):
            raise ValueError(f'Expected {name} unique nonempty string IDs in a single match_id index; '
                             f'actual {index!r}')



def _valid_classes(y, task):
    if task not in ORDERS: raise ValueError('Unknown classification task')
    y=np.asarray(y)
    if y.ndim!=1 or len(y)==0 or not all(v in ORDERS[task] for v in y.tolist()):
        raise ValueError('Invalid or missing classification labels')
    return y


def _probabilities(p,n,k):
    try: raw=np.asarray(p); p=np.asarray(p,dtype=float)
    except (ValueError,TypeError): raise ValueError('Invalid probability input') from None
    if p.shape!=(n,k) or not np.isfinite(p).all() or ((p<0)|(p>1)).any():
        raise ValueError('Invalid probability shape, range or finiteness')
    epsilon=np.finfo(raw.dtype).eps if np.issubdtype(raw.dtype,np.floating) else np.finfo(float).eps
    if not np.allclose(p.sum(axis=1),1,atol=max(1e-12,k*epsilon),rtol=0):
        raise ValueError('Probability rows must sum to one')
    return p


def classification_metrics(y, p, *, order, task):
    if task not in ORDERS: raise ValueError('Unknown classification task')
    if list(order)!=ORDERS[task]:
        raise ValueError(f'Expected probability class order {ORDERS[task]!r}; actual {list(order)!r}')
    _validate_named_inputs(y, p, ORDERS[task])
    y=_valid_classes(y,task)
    p=_probabilities(p,len(y),len(order))
    indices=np.array([order.index(label) for label in y.tolist()])
    clipped=np.clip(p,1e-15,1-1e-15)
    clipped=clipped/clipped.sum(axis=1,keepdims=True)
    loss=float(-np.log(clipped[np.arange(len(y)),indices]).mean())
    if task=='wdl':
        prediction=np.array(order)[p.argmax(axis=1)]
        onehot=np.eye(3)[indices]
        return dict(log_loss=loss,accuracy=float(accuracy_score(y,prediction)),
                    macro_f1=float(f1_score(y,prediction,labels=order,average='macro',zero_division=0)),
                    brier=float(((p-onehot)**2).sum(axis=1).mean()))
    prediction=(p[:,1]>=.5).astype(int)
    both=len(np.unique(y))==2
    return dict(log_loss=loss,accuracy=float(accuracy_score(y,prediction)),
                f1=float(f1_score(y,prediction,pos_label=1,zero_division=0)),
                brier=float(((p[:,1]-y)**2).mean()),
                roc_auc=float(roc_auc_score(y,p[:,1])) if both else None,
                roc_auc_reason=None if both else 'Both classes required')


def _goal_array(values, *, rates=False):
    try: a=np.asarray(values,dtype=float)
    except (ValueError,TypeError): raise ValueError('Invalid goal array') from None
    if a.ndim!=2 or a.shape[1]!=2 or not len(a) or not np.isfinite(a).all():
        raise ValueError('Goals require a finite nonempty (n,2) array in home,away order')
    if rates:
        if (a<=0).any(): raise ValueError('Goal rates must be strictly positive')
    elif (a<0).any() or (a!=np.floor(a)).any():
        raise ValueError('Observed goals must be nonnegative integers')
    return a


def goal_metrics(truth, rates):
    _validate_named_inputs(truth, rates, GOAL_COLUMNS, goals=True)
    truth=_goal_array(truth); rates=_goal_array(rates,rates=True)
    if truth.shape!=rates.shape: raise ValueError('Goal alignment mismatch')
    result={}
    for i,side in enumerate(('home','away')):
        error=truth[:,i]-rates[:,i]
        result[side+'_mae']=float(np.abs(error).mean())
        result[side+'_rmse']=float(np.sqrt((error**2).mean()))
        result[side+'_poisson_deviance']=float(mean_poisson_deviance(truth[:,i],rates[:,i]))
    result['mean_poisson_deviance']=(result['home_poisson_deviance']+result['away_poisson_deviance'])/2
    result['joint_nll']=float(-poisson.logpmf(truth,rates).sum(axis=1).mean())
    if not all(np.isfinite(v) for v in result.values()): raise ValueError('Non-finite goal metrics')
    return result

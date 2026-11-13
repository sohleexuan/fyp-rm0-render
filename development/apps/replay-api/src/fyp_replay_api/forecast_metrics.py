"""Arithmetic-only implementation of the existing epl_models.metrics protocol.

The lightweight history environment has no numerical/model dependencies. Parity
tests call the original functions in the existing numerical environment instead.
No saved probability is normalized or clipped in place.
Probability admission follows NFR6, rather than the offline helper's tighter sum
guard; metric formulas and decision rules remain unchanged.
"""
import math

VERSION='saved-forecast-metrics-v1.2'
PROBABILITY_SUM_TOLERANCE=1e-6  # NFR6; closed bounds on the computed float sum.
RULES={
    'version':VERSION,'reference':'epl_models.metrics.classification_metrics / goal_metrics',
    'wdl_decision':'argmax in H,D,A order; first maximum wins exact ties',
    'ou_decision':'Over if P(Over) >= 0.5; otherwise Under',
    'wdl_f1':'H,D,A fixed labels; F1=2TP/(2TP+FP+FN); zero denominator=0; macro is their mean',
    'log_loss':'natural log; clip a calculation copy to [1e-15,1-1e-15], then row-normalize',
    'wdl_brier':'mean sum of squared errors across H,D,A; no division by 3; ideal range 0..2, up to 2+(1e-6)^2 with accepted sum residuals; no clipping',
    'ou_brier':'mean (P(Over)-actual_over)^2 (range 0..1)',
    'goals_mae':'home and away mean absolute errors; overall is their equally weighted mean',
    'goals_rmse':'home and away root mean squared errors, reported separately from MAE',
    'goals_poisson_deviance':'home/away mean 2*(y*ln(y/lambda)-y+lambda), with y=0 term 2*lambda; mean is their equally weighted average',
    'goals_joint_nll':'mean independent home/away joint negative log likelihood: sum(lambda-y*ln(lambda)+lgamma(y+1)); untruncated Poisson support; not classifier Log Loss',
    'probabilities':'NFR6: finite numeric values strictly in [0,1]; math.fsum within [1-1e-6,1+1e-6], endpoints included; booleans rejected; no input repair',
}


def finite(value):return type(value) in (int,float) and math.isfinite(value)


def probabilities(values,count):
    if (not isinstance(values,(list,tuple)) or len(values)!=count or
        any(not finite(v) or not 0<=v<=1 for v in values) or
        not 1-PROBABILITY_SUM_TOLERANCE<=math.fsum(values)<=1+PROBABILITY_SUM_TOLERANCE):
        raise ValueError('INVALID_PROBABILITIES')
    return tuple(values)


def metric_names(task):
    return ['accuracy','macro_f1','f1_H','f1_D','f1_A','log_loss','brier'] if task=='wdl' else ['accuracy','log_loss','brier'] if task=='ou' else ['home_mae','away_mae','overall_mae','home_rmse','away_rmse','home_poisson_deviance','away_poisson_deviance','mean_poisson_deviance','joint_nll']


def _poisson_deviance(actual,rate):
    if actual==0:return 2*rate
    relative=(rate-actual)/actual
    # r-log1p(r) loses precision near zero. Its local series preserves the
    # nonnegative deviance without clamping the result or changing saved rates.
    if abs(relative)<1e-4:
        term=math.fsum((-1)**power*relative**power/power for power in range(2,10))
        return 2*actual*term
    return 2*math.fsum([actual*(math.log(actual)-math.log(rate)),rate-actual])


def calculate(task,samples):
    if task not in ('wdl','ou','goals'):raise ValueError('INVALID_TASK')
    if not samples:return {key:None for key in metric_names(task)}
    if task=='goals':
        errors=[];deviances=[];nll=[]
        for actual,predicted in samples:
            if len(actual)!=2 or len(predicted)!=2 or any(type(v)is not int or v<0 for v in actual) or any(not finite(v) or v<=0 for v in predicted):raise ValueError('INVALID_GOALS')
            errors.append([abs(a-p) for a,p in zip(actual,predicted,strict=True)])
            deviances.append([_poisson_deviance(a,p) for a,p in zip(actual,predicted,strict=True)])
            nll.append(math.fsum(p-a*math.log(p)+math.lgamma(a+1) for a,p in zip(actual,predicted,strict=True)))
        try:
            home,away=[math.fsum(row[i] for row in errors)/len(errors) for i in (0,1)]
            result={'home_mae':home,'away_mae':away,'overall_mae':(home+away)/2}
            for i,side in enumerate(('home','away')):
                result[side+'_rmse']=math.sqrt(math.fsum(row[i]**2 for row in errors)/len(errors))
                result[side+'_poisson_deviance']=math.fsum(row[i] for row in deviances)/len(deviances)
            result['mean_poisson_deviance']=(result['home_poisson_deviance']+result['away_poisson_deviance'])/2
            result['joint_nll']=math.fsum(nll)/len(nll)
        except (OverflowError,ValueError):raise ValueError('INVALID_GOAL_METRICS') from None
        if any(not finite(v) or v<0 for v in result.values()):raise ValueError('INVALID_GOAL_METRICS')
        return result
    order=['H','D','A'] if task=='wdl' else ['Under','Over']
    truth=[];decisions=[];losses=[];briers=[]
    for actual,values in samples:
        if actual not in order:raise ValueError('INVALID_ACTUAL')
        p=probabilities(values,len(order));index=order.index(actual)
        decisions.append(max(range(3),key=lambda i:p[i]) if task=='wdl' else int(p[1]>=.5));truth.append(index)
        clipped=[min(max(value,1e-15),1-1e-15) for value in p]
        losses.append(-math.log(clipped[index]/math.fsum(clipped)))
        briers.append(math.fsum((value-int(i==index))**2 for i,value in enumerate(p)) if task=='wdl' else (p[1]-index)**2)
    n=len(samples);result={'accuracy':sum(a==b for a,b in zip(truth,decisions,strict=True))/n,'log_loss':math.fsum(losses)/n,'brier':math.fsum(briers)/n}
    if task=='wdl':
        f1=[]
        for i,label in enumerate(order):
            tp=sum(a==i and b==i for a,b in zip(truth,decisions,strict=True));denominator=sum(a==i for a in truth)+sum(b==i for b in decisions)
            score=2*tp/denominator if denominator else 0.;result['f1_'+label]=score;f1.append(score)
        result['macro_f1']=math.fsum(f1)/3
    return result

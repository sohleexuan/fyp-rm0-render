"""Independent goal distributions with bounded, disclosed truncation error."""

import numpy as np
from scipy.stats import poisson


def most_likely_scoreline(log_matrix):
    matrix=np.asarray(log_matrix,dtype=float)
    if matrix.ndim!=2 or not matrix.size or np.isnan(matrix).any() or np.isposinf(matrix).any() or not np.isfinite(matrix).any():
        raise ValueError('Invalid score log-probability matrix')
    candidates=np.argwhere(matrix >= matrix.max()-1e-12)
    i,j=min(candidates.tolist(),key=lambda pair:(sum(pair),pair[0],pair[1]))
    return int(i),int(j)


def score_distribution(lambda_home,lambda_away):
    try: lh,la=float(lambda_home),float(lambda_away)
    except (ValueError,TypeError): raise ValueError('Invalid Poisson rates') from None
    if not np.isfinite([lh,la]).all() or min(lh,la)<=0:
        raise ValueError('Poisson rates must be positive and finite')
    for k in range(10,101):
        sh,sa=poisson.sf(k,lh),poisson.sf(k,la)
        tail=float(sh+sa-sh*sa)
        if tail<=1e-10: break
    else: raise ValueError('Poisson tail exceeds tolerance at K=100')
    goals=np.arange(k+1)
    log_matrix=poisson.logpmf(goals,lh)[:,None]+poisson.logpmf(goals,la)[None,:]
    raw=np.exp(log_matrix)
    if not np.isfinite(raw).all() or raw.sum()<=0: raise ValueError('Invalid Poisson score matrix')
    matrix=raw/raw.sum()
    wdl=np.array([np.tril(matrix,-1).sum(),np.trace(matrix),np.triu(matrix,1).sum()])
    under=float(poisson.cdf(2,lh+la))
    return dict(K=k,tail_mass=tail,raw_matrix=raw,matrix=matrix,
                home_goal_distribution=matrix.sum(axis=1),away_goal_distribution=matrix.sum(axis=0),
                wdl=wdl,ou=np.array([under,1-under]),
                expected_home_goals=lh,expected_away_goals=la,
                most_likely_scoreline=most_likely_scoreline(log_matrix))

"""Deterministic reference estimators fitted only by fold-local pipelines."""

import numpy as np
from sklearn.base import BaseEstimator
from sklearn.utils.validation import check_is_fitted

from .metrics import ORDERS, _valid_classes, _goal_array


class FrequencyBaseline(BaseEstimator):
    def __init__(self, task='wdl', alpha=1.0):
        self.task=task
        self.alpha=alpha

    def fit(self,X,y):
        y=_valid_classes(y,self.task)
        if len(X)!=len(y) or self.alpha!=1: raise ValueError('Baseline alignment or frozen Laplace contract violation')
        self.classes_=np.array(ORDERS[self.task])
        self.counts_=np.array([(y==c).sum() for c in self.classes_])
        self.probabilities_=(self.counts_+self.alpha)/(len(y)+len(self.classes_)*self.alpha)
        return self

    def predict_proba(self,X):
        check_is_fitted(self,'probabilities_')
        return np.tile(self.probabilities_,(len(X),1))

    def predict(self,X):
        p=self.predict_proba(X)
        if self.task=='ou': return (p[:,1]>=.5).astype(int)
        return self.classes_[p.argmax(axis=1)]


class MeanGoalBaseline(BaseEstimator):
    def __init__(self, floor=1e-12): self.floor=floor

    def fit(self,X,y):
        goals=_goal_array(y)
        if len(X)!=len(goals) or self.floor!=1e-12: raise ValueError('Goal baseline alignment or floor contract violation')
        self.raw_means_=goals.mean(axis=0)
        self.rates_=np.maximum(self.raw_means_,self.floor)
        self.floor_used_=(self.raw_means_<self.floor).tolist()
        return self

    def predict(self,X):
        check_is_fitted(self,'rates_')
        return np.tile(self.rates_,(len(X),1))

"""Fold-local sklearn transformer with stable columns and explicit fallback."""

import warnings
import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.preprocessing import StandardScaler
from sklearn.utils.validation import check_is_fitted

from .features import feature_columns


class ModelPreprocessor(TransformerMixin, BaseEstimator):
    def __init__(self, feature_set='C', scale=False):
        self.feature_set = feature_set
        self.scale = scale

    def _array(self, X):
        columns = feature_columns(self.feature_set)
        if not isinstance(X,pd.DataFrame) or list(X.columns)!=columns or X.empty:
            raise ValueError('Preprocessing requires exactly the ordered allowlist columns')
        try: array=X.to_numpy(dtype=float)
        except (ValueError,TypeError): raise ValueError('Invalid numerical preprocessing input') from None
        if np.isinf(array).any(): raise ValueError('Infinite preprocessing input')
        return array

    def fit(self, X, y=None):
        array=self._array(X)
        self.feature_names_in_=np.array(feature_columns(self.feature_set),dtype=object)
        self.n_features_in_=len(self.feature_names_in_)
        self.medians_=np.array([np.median(c[~np.isnan(c)]) if (~np.isnan(c)).any() else 0.0 for c in array.T])
        empty=np.isnan(array).all(axis=0)
        self.fallback_columns_=self.feature_names_in_[empty].tolist()
        if self.fallback_columns_:
            warnings.warn('Training all-null feature columns: zero fallback used',UserWarning)
        filled=np.where(np.isnan(array),self.medians_,array)
        self.scaler_=StandardScaler().fit(filled) if self.scale else None
        self.fit_rows_=len(array)
        return self

    def transform(self, X):
        check_is_fitted(self,'medians_')
        array=self._array(X)
        missing=np.isnan(array)
        filled=np.where(missing,self.medians_,array)
        if self.scaler_ is not None: filled=self.scaler_.transform(filled)
        output=np.column_stack([filled,missing.astype(float)])
        if not np.isfinite(output).all(): raise ValueError('Non-finite transformed features')
        return output

    def get_feature_names_out(self, input_features=None):
        check_is_fitted(self,'medians_')
        return np.array(list(self.feature_names_in_)+[c+'__missing' for c in self.feature_names_in_],dtype=object)

    def summary(self):
        check_is_fitted(self,'medians_')
        return dict(fit_rows=self.fit_rows_,medians=self.medians_.tolist(),fallback_columns=self.fallback_columns_,
                    transformed_columns=self.get_feature_names_out().tolist(),scale=self.scale,
                    scaler_mean=self.scaler_.mean_.tolist() if self.scale else None,
                    scaler_scale=self.scaler_.scale_.tolist() if self.scale else None)

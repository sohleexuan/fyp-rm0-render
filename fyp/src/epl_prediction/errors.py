"""Stable, payload-free application errors; no partial predictions on failure."""


class PredictionError(ValueError):
    def __init__(self, code, *, component_id=None):
        self.code = code
        self.component_id = component_id
        super().__init__(code)

    def to_dict(self):
        return {'error': {'code': self.code, 'component_id': self.component_id}}


def require(condition, code, *, component_id=None):
    if not condition:
        raise PredictionError(code, component_id=component_id)

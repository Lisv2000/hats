"""Minimal numpy ML models for the research layer: Ridge, Logistic (IRLS), Quantile (pinball IRLS)."""

from __future__ import annotations

import numpy as np


def add_intercept(X: np.ndarray) -> np.ndarray:
    return np.hstack([np.ones((len(X), 1)), X])


class Ridge:
    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = alpha
        self.coef: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> Ridge:
        Xc = add_intercept(X)
        A = Xc.T @ Xc + self.alpha * np.eye(Xc.shape[1])
        self.coef = np.linalg.solve(A, Xc.T @ y)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.coef is not None
        out: np.ndarray = add_intercept(X) @ self.coef
        return out


class Logistic:
    def __init__(self, l2: float = 1.0, iters: int = 25) -> None:
        self.l2 = l2
        self.iters = iters
        self.coef: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> Logistic:
        Xc = add_intercept(X)
        w = np.zeros(Xc.shape[1])
        for _ in range(self.iters):
            p = 1.0 / (1.0 + np.exp(-(Xc @ w)))
            W = p * (1.0 - p) + 1e-9
            grad = Xc.T @ (y - p) - self.l2 * w
            H = Xc.T @ (Xc * W[:, None]) + self.l2 * np.eye(Xc.shape[1])
            step = np.linalg.solve(H, grad)
            w = w + step
            if np.max(np.abs(step)) < 1e-6:
                break
        self.coef = w
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.coef is not None
        z = add_intercept(X) @ self.coef
        out: np.ndarray = 1.0 / (1.0 + np.exp(-z))
        return out


class QuantileRegressor:
    def __init__(self, tau: float = 0.5, l2: float = 1.0, iters: int = 30) -> None:
        self.tau = tau
        self.l2 = l2
        self.iters = iters
        self.coef: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> QuantileRegressor:
        Xc = add_intercept(X)
        w = np.linalg.lstsq(Xc, y, rcond=None)[0]
        for _ in range(self.iters):
            resid = y - Xc @ w
            # proper pinball IRLS weights: (tau or 1-tau) / |residual|
            weights = np.where(resid >= 0, self.tau, 1.0 - self.tau) / np.maximum(np.abs(resid), 1e-6)
            WX = Xc * weights[:, None]
            A = Xc.T @ WX + self.l2 * np.eye(Xc.shape[1])
            b = WX.T @ y
            w_new = np.linalg.solve(A, b)
            if np.max(np.abs(w_new - w)) < 1e-5:
                w = w_new
                break
            w = w_new
        self.coef = w
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.coef is not None
        out: np.ndarray = add_intercept(X) @ self.coef
        return out


def ic(pred: np.ndarray, y: np.ndarray) -> float:
    if len(y) < 10:
        return float("nan")
    return float(np.corrcoef(pred, y)[0, 1])


def top_decile_mean(pred: np.ndarray, y: np.ndarray) -> tuple[float, int]:
    k = max(int(len(pred) * 0.1), 1)
    idx = np.argsort(pred)[-k:]
    return float(np.mean(y[idx])), int(k)

"""Probability distribution specifications and sampling functions."""

from gliderx.distributions.multivariate import flatten_frequency_table
from gliderx.distributions.sampling import positive_gaussian, positive_normal, sample
from gliderx.distributions.spec import Distribution, DistributionSource, coerce_distribution

__all__ = [
    "Distribution",
    "DistributionSource",
    "coerce_distribution",
    "flatten_frequency_table",
    "positive_gaussian",
    "positive_normal",
    "sample",
]

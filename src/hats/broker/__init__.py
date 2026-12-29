"""Broker adapters: abstract interface, PAPER simulation, T-Invest REST."""

from hats.broker.base import (
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerUnavailableError,
    InstrumentNotFoundError,
    LiveTradingDisabled,
    OrderNotFoundError,
    OrderRejectedError,
)
from hats.broker.paper import PaperBroker
from hats.broker.tbank import TInvestBroker

__all__ = [
    "Broker",
    "BrokerAuthError",
    "BrokerError",
    "BrokerUnavailableError",
    "InstrumentNotFoundError",
    "LiveTradingDisabled",
    "OrderNotFoundError",
    "OrderRejectedError",
    "PaperBroker",
    "TInvestBroker",
]

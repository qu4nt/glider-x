"""GLIDER Example 4: Bank Teller with Two Functions, migrated to GLIDER-X.

Customers arrive with exponential interarrival times (mean 3.97) and are
assigned one of two teller procedures with probability 0.5: cash withdrawal
(``CASHWITH``) or cash/check deposit (``DEPOSIT``). The teller executes the
procedure named by the customer's typed ``procedure`` message field, updates a
running balance, and serves the customer for the procedure-dependent duration.
A Result node reports the daily balance at time 240.

The legacy message field has procedure type. GLIDER-X represents it as a typed
``TellerProcedure`` enum selector on the message and dispatches to explicit
native Python handler callbacks through a procedure-to-handler mapping. Message
payloads stay scalar and serializable; procedure behaviour lives in model code.

Run from the repository root:

    uv run glider-x run examples/bank_teller.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters without editing
the model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, cast

import gliderx as gx
from gliderx.distributions import positive_normal

MODEL_NAME = "bank_teller"
ENTRANCE_NODE = "entrance"
TELLER_NODE = "teller"
EXIT_NODE = "exit"
RESULT_NODE = "result"
TRANSACTIONS_TABLE = "teller_transactions"
TRANSACTION_COLUMNS = (
    "started_at",
    "procedure",
    "amount",
    "processing_time",
    "balance_after",
)
BALANCE_METRIC = "balance"
DAILY_BALANCE_METRIC = "daily_balance"
REPORTED_AT_METRIC = "result.reported_at"


class TellerProcedure(gx.Enum):
    """Legacy procedure constants ``CASHWITH`` and ``DEPOSIT``."""

    CASH_WITHDRAWAL = 1
    DEPOSIT = 2


class Customer(gx.Message):
    """A bank customer carrying the procedure selected at the entrance."""

    procedure: TellerProcedure


@gx.parameters
class BankTellerParameters:
    """Scenario parameters corresponding to the legacy INIT/procedure values."""

    mean_interarrival: Annotated[float, gx.Positive()] = 3.97
    withdrawal_probability: Annotated[float, gx.Probability()] = 0.5
    initial_balance: Annotated[float, gx.Finite()] = 0.0
    horizon: Annotated[float, gx.Positive()] = 240.0
    withdrawal_phase_mean: Annotated[float, gx.Positive()] = 750.0
    withdrawal_shape: Annotated[int, gx.PositiveInt()] = 4
    withdrawal_time_per_unit: Annotated[float, gx.NonNegative()] = 0.00064
    withdrawal_base_time: Annotated[float, gx.NonNegative()] = 2.0
    withdrawal_overhead_max: Annotated[float, gx.NonNegative()] = 0.8
    deposit_mean: Annotated[float, gx.Positive()] = 3200.0
    deposit_std_dev: Annotated[float, gx.NonNegative()] = 250.0
    deposit_time_per_unit: Annotated[float, gx.NonNegative()] = 0.00061
    deposit_base_time: Annotated[float, gx.NonNegative()] = 1.0
    deposit_noise_mean: Annotated[float, gx.Finite()] = 0.0
    deposit_noise_std_dev: Annotated[float, gx.NonNegative()] = 1.0


@dataclass(frozen=True, slots=True)
class ProcedureOutcome:
    """Amount and balance effect produced by a teller procedure handler."""

    amount: float
    balance_delta: float
    processing_time: float


type ProcedureHandler = Callable[[gx.ModelContext, Customer], ProcedureOutcome]


def build_model(parameters: BankTellerParameters | None = None) -> gx.Model:
    """Build the bank teller model for the supplied scenario parameters."""
    params = parameters if parameters is not None else BankTellerParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 4: a bank teller dispatches typed customer messages "
            "to withdrawal or deposit procedures, tracks balance, and reports "
            "the daily balance at the result horizon."
        ),
    )
    transactions = model.add_table_recorder(
        TRANSACTIONS_TABLE,
        TRANSACTION_COLUMNS,
        description=(
            "One row per teller procedure execution: service start time, "
            "procedure, generated amount, processing time, and balance after."
        ),
    )

    def cash_withdrawal(ctx: gx.ModelContext, _customer: Customer) -> ProcedureOutcome:
        """Legacy CASHWITH: Erlang withdrawal, debit balance, timed service."""
        amount = ctx.rng.erlang(params.withdrawal_shape, params.withdrawal_phase_mean)
        processing_time = (
            params.withdrawal_time_per_unit * amount
            + params.withdrawal_base_time
            + ctx.rng.uniform(0.0, params.withdrawal_overhead_max)
        )
        return ProcedureOutcome(
            amount=amount,
            balance_delta=-amount,
            processing_time=processing_time,
        )

    def deposit(ctx: gx.ModelContext, _customer: Customer) -> ProcedureOutcome:
        """Legacy DEPOSIT: positive Gaussian deposit, credit balance, clamped time."""
        amount = positive_normal(
            ctx.rng,
            mean=params.deposit_mean,
            std_dev=params.deposit_std_dev,
        )
        processing_time = (
            params.deposit_time_per_unit * amount
            + params.deposit_base_time
            + ctx.rng.normal(
                params.deposit_noise_mean,
                params.deposit_noise_std_dev,
            )
        )
        if processing_time < 0.0:
            processing_time = 0.0
        return ProcedureOutcome(
            amount=amount,
            balance_delta=amount,
            processing_time=processing_time,
        )

    handlers: dict[TellerProcedure, ProcedureHandler] = {
        TellerProcedure.CASH_WITHDRAWAL: cash_withdrawal,
        TellerProcedure.DEPOSIT: deposit,
    }

    def serve_customer(ctx: gx.ModelContext, message: gx.Message) -> float:
        """Dispatch the customer's procedure, update balance, and record it."""
        customer = cast("Customer", message)
        handler = handlers.get(customer.procedure)
        if handler is None:
            raise gx.AuthoringError(
                f"Teller procedure {customer.procedure!r} has no registered handler."
            )
        outcome = handler(ctx, customer)
        balance_after = cast(
            "float",
            ctx.increment_metric(
                BALANCE_METRIC,
                outcome.balance_delta,
                initial=params.initial_balance,
                unit="currency",
                description="Teller account balance (legacy BALANCE).",
            ),
        )
        ctx.record_row(
            transactions,
            started_at=ctx.now,
            procedure=int(customer.procedure),
            amount=outcome.amount,
            processing_time=outcome.processing_time,
            balance_after=balance_after,
        )
        return outcome.processing_time

    teller = gx.Resource(
        TELLER_NODE,
        capacity=1,
        service_time=serve_customer,
    )

    def choose_customer(ctx: gx.ModelContext) -> Customer:
        """Legacy entrance assignment: BER(0.5) selects the procedure field."""
        if ctx.rng.bernoulli(params.withdrawal_probability):
            procedure = TellerProcedure.CASH_WITHDRAWAL
        else:
            procedure = TellerProcedure.DEPOSIT
        return Customer(procedure=procedure)

    entrance = gx.Input(
        ENTRANCE_NODE,
        message=Customer,
        payload=choose_customer,
        interarrival=gx.Distribution("exponential", mean=params.mean_interarrival),
    )
    exit_node = gx.Exit(EXIT_NODE)

    def report_daily_balance(ctx: gx.ModelContext) -> None:
        """Legacy Result action: output BALANCE as DAYLY BALANCE and end."""
        balance = cast(
            "float",
            ctx.get_metric(BALANCE_METRIC, params.initial_balance),
        )
        ctx.set_metric(
            BALANCE_METRIC,
            balance,
            unit="currency",
            description="Teller account balance (legacy BALANCE).",
        )
        ctx.set_metric(
            DAILY_BALANCE_METRIC,
            balance,
            unit="currency",
            description="Teller balance reported at the horizon (legacy DAYLY BALANCE).",
        )
        ctx.set_metric(
            REPORTED_AT_METRIC,
            ctx.now,
            unit="time",
            description="Time at which Autonomous node 'result' ran.",
        )
        ctx.end_simulation()

    result_node = gx.Autonomous(RESULT_NODE, on_activate=report_daily_balance)

    model.add(entrance)
    model.add(teller)
    model.add(exit_node)
    model.add(result_node)
    model.connect(entrance, teller)
    model.connect(teller, exit_node)
    model.connect(exit_node)
    model.connect(result_node)
    model.activate(entrance, at=0.0)
    # Stop at the legacy RESULT activation time after same-time events.
    model.activate(result_node, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: BankTellerParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run Example 4, returning the immutable result."""
    params = parameters if parameters is not None else BankTellerParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = BankTellerParameters()
model = build_model(parameters)

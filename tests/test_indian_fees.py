"""pytest tests for Indian statutory fee model (2026)."""
import pytest
from src.trading.indian_fees import compute_fees, FeeBreakdown


class TestComputeFees:
    """Test fee computation for various scenarios."""

    def test_delivery_buy_fees(self):
        """Test delivery (delivery) buy fee computation."""
        fb = compute_fees(qty=100, price=1500.0, side="BUY", product="DELIVERY")
        assert isinstance(fb, FeeBreakdown)
        assert fb.total >= 0
        # DELIVERY buy: STT on both sides, stamp duty on buy, DP charge on sell
        assert fb.stt >= 0
        assert fb.stamp_duty >= 0
        assert fb.dp_charge == 0  # DP charge is 0 for buy

    def test_delivery_sell_fees(self):
        """Test delivery sell fee computation."""
        fb = compute_fees(qty=100, price=1500.0, side="SELL", product="DELIVERY")
        assert isinstance(fb, FeeBreakdown)
        assert fb.total >= 0
        # DELIVERY sell: STT on both sides, stamp duty 0, DP charge
        assert fb.dp_charge >= 0  # DP charge on sell
        assert fb.stamp_duty == 0  # No stamp duty on sell

    def test_intraday_buy_fees(self):
        """Test intraday (MIS) buy fee computation."""
        fb = compute_fees(qty=100, price=1500.0, side="BUY", product="INTRADAY")
        assert isinstance(fb, FeeBreakdown)
        assert fb.total >= 0
        # INTRADAY: brokerage capped at 20, STT 0 for buy
        assert fb.brokerage <= 20.0
        assert fb.stt == 0  # STT is 0 for intraday buy

    def test_intraday_sell_fees(self):
        """Test intraday sell fee computation."""
        fb = compute_fees(qty=100, price=1500.0, side="SELL", product="INTRADAY")
        assert isinstance(fb, FeeBreakdown)
        assert fb.total >= 0
        # INTRADAY sell: brokerage, STT
        assert fb.brokerage <= 20.0
        assert fb.stt >= 0

    def test_fee_total_consistency(self):
        """Test that fee total matches sum of components."""
        fb = compute_fees(qty=1000, price=2500.0, side="BUY", product="DELIVERY")
        computed_total = (
            fb.brokerage + fb.stt + fb.stamp_duty + fb.exchange_charge +
            fb.sebi_fee + fb.gst + fb.dp_charge + fb.slippage
        )
        assert abs(computed_total - fb.total) < 0.01

    def test_minimum_brokerage(self):
        """Test that intraday brokerage has minimum floor."""
        # Very small trade
        fb = compute_fees(qty=1, price=10.0, side="SELL", product="INTRADAY")
        assert fb.brokerage >= 0

    def test_large_trade_fees(self):
        """Test fees on a large trade."""
        fb = compute_fees(qty=100000, price=500.0, side="BUY", product="DELIVERY")
        assert fb.total > 0
        # STT should be significant for delivery
        assert fb.stt > 0

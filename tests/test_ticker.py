"""pytest tests for ticker normalization."""
from src.trading.ticker import normalize


class TestNormalize:
    """Test NSE/BSE ticker normalization."""

    def test_ns_already_normalized(self):
        """Test that already NS-normalized tickers are returned as-is."""
        assert normalize("RELIANCE.NS") == "RELIANCE.NS"
        assert normalize("TCS.NS") == "TCS.NS"

    def test_bo_already_normalized(self):
        """Test that already BO-normalized tickers are returned as-is."""
        assert normalize("INFY.BO") == "INFY.BO"
        assert normalize("SBIN.BO") == "SBIN.BO"

    def test_bare_symbol_ns(self):
        """Test that bare symbols get .NS suffix."""
        assert normalize("RELIANCE") == "RELIANCE.NS"
        assert normalize("TCS") == "TCS.NS"
        assert normalize("HDFCBANK") == "HDFCBANK.NS"

    def test_delisted_hdfc_guard(self):
        """Test that delisted HDFC / HDFC.NS raises guided ValueError."""
        import pytest
        for bad in ("HDFC", "HDFC.NS", "hdfc.ns", "HDFC.BO"):
            with pytest.raises(ValueError, match="HDFCBANK"):
                normalize(bad)

    def test_global_tickers_preserved(self):
        """Test that known global tickers and commodity/FX tickers preserve their format."""
        assert normalize("AAPL") == "AAPL"
        assert normalize("NVDA") == "NVDA"
        assert normalize("GC=F") == "GC=F"
        assert normalize("BTC-USD") == "BTC-USD"

    def test_bare_symbol_bo(self):
        """Test that 6-digit numbers get .BO suffix (BSE format)."""
        assert normalize("532540") == "532540.BO"  # Reliance BSE code
        assert normalize("631312") == "631312.BO"

    def test_empty_symbol(self):
        """Test empty symbol handling."""
        result = normalize("")
        # Should return .NS by default
        assert result.endswith(".NS")

    def test_whitespace_handling(self):
        """Test that whitespace is stripped."""
        assert normalize("  RELIANCE  ") == "RELIANCE.NS"
        assert normalize(".NS") == ".NS"  # Already has suffix

    def test_indices_preserved(self):
        """Index tickers starting with ^ must be preserved without .NS suffix."""
        assert normalize("^NSEI") == "^NSEI"
        assert normalize(" ^bsesn ") == "^BSESN"
        assert normalize("^NSEBANK") == "^NSEBANK"
        assert normalize("^INDIAVIX") == "^INDIAVIX"

    def test_indian_index_aliases_resolved(self):
        """Common Indian index names and .NS-suffixed aliases resolve to exact ^ tickers."""
        for alias, expected in (
            ("NIFTY", "^NSEI"),
            ("NIFTY50", "^NSEI"),
            ("NIFTY 50", "^NSEI"),
            ("NIFTY.NS", "^NSEI"),
            ("SENSEX", "^BSESN"),
            ("BSE SENSEX", "^BSESN"),
            ("SENSEX.NS", "^BSESN"),
            ("BANKNIFTY", "^NSEBANK"),
            ("NIFTY BANK", "^NSEBANK"),
            ("BANKNIFTY.NS", "^NSEBANK"),
            ("INDIAVIX", "^INDIAVIX"),
            ("INDIA VIX", "^INDIAVIX"),
            ("VIX", "^INDIAVIX"),
            ("INDIAVIX.NS", "^INDIAVIX"),
            ("NIFTYIT", "^CNXIT"),
            ("NIFTY IT", "^CNXIT"),
            ("CNXIT", "^CNXIT"),
        ):
            assert normalize(alias) == expected

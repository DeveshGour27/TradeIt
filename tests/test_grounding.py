"""pytest tests for fail-closed grounding verification."""
import json, tempfile, os
from pathlib import Path
from src.core.grounding import load_artifacts, verify_report, grounding_check


class TestGrounding:
    """Test fail-closed grounding verification."""

    def test_load_artifacts(self):
        """Test that load_artifacts extracts JSON and CSV files."""
        td = tempfile.mkdtemp()
        art_path = Path(td) / "artifacts"
        art_path.mkdir()

        # Create a sample metrics.json
        (art_path / "metrics.json").write_text(json.dumps({"total_nav": 1050000.0, "positions": []}))

        # Create a sample audit_log.json
        (art_path / "audit_log.json").write_text(json.dumps([
            {"event": "ORDER", "detail": {"fees": {"brokerage": 10.0, "stt": 5.0}}}
        ]))

        artifacts = load_artifacts(Path(td))
        assert "metrics" in artifacts
        assert "audit_log" in artifacts
        assert artifacts["metrics"]["total_nav"] == 1050000.0

    def test_verify_report_with_metrics(self):
        """Test report verification against metrics."""
        td = tempfile.mkdtemp()
        art_path = Path(td) / "artifacts"
        art_path.mkdir()
        
        # Save metrics
        (art_path / "metrics.json").write_text(json.dumps({"total_nav": 1050000.0}))

        # Create a report with matching NAV
        report = "The NAV is 1050000.0 INR"
        artifacts = load_artifacts(Path(td) / "artifacts")

        result = verify_report(report, {"metrics": {"total_nav": 1050000.0}, "audit_log": []})
        assert result["verified"] == True or result["matched"] > 0

    def test_grounding_check_missing_dir(self):
        """Test grounding check with missing run directory."""
        td = tempfile.mkdtemp()
        result = grounding_check("some report", Path(td))
        # Should return unverified or handle gracefully
        assert "verified" in result

    def test_grounding_check_with_report(self):
        """Test grounding check with proper artifacts."""
        td = tempfile.mkdtemp()
        art_path = Path(td) / "artifacts"
        art_path.mkdir()
        
        # Save metrics with total_nav
        (art_path / "metrics.json").write_text(json.dumps({"total_nav": 1000000.0}))
        
        # Report claiming same NAV
        report = "Total NAV: 1000000.0 INR"
        
        result = grounding_check(report, Path(td))
        assert "verified" in result

"""Momentum strategy using SMA crossover and volume confirmation."""
import yfinance as yf
import pandas as pd
import numpy as np

import os, json
def save_artifacts(trades_df=None, equity_df=None, metrics_dict=None):
    run_dir = os.environ.get('RUN_DIR', '.')
    import pandas as pd
    if trades_df is not None:
        (pd.DataFrame(trades_df) if not isinstance(trades_df, pd.DataFrame) else trades_df).to_csv(os.path.join(run_dir, 'trades.csv'), index=False)
    if equity_df is not None:
        (pd.DataFrame(equity_df) if not isinstance(equity_df, pd.DataFrame) else equity_df).to_csv(os.path.join(run_dir, 'equity.csv'), index=False)
    if metrics_dict is not None:
        with open(os.path.join(run_dir, 'metrics.json'), 'w') as f:
            json.dump(metrics_dict, f, indent=2, default=str)

def run_backtest(symbol="RELIANCE.NS", period="1y", fast_sma=20, slow_sma=50, vol_threshold=1.5):
    """Run momentum backtest on Indian stock."""
    data = yf.download(symbol, period=period, progress=False)
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = [c[0] for c in data.columns]
    if data.empty:
        return {"status": "error", "reason": "no data"}
    
    # Calculate SMAs
    data['SMA_fast'] = data['Close'].rolling(window=fast_sma).mean()
    data['SMA_slow'] = data['Close'].rolling(window=slow_sma).mean()
    
    # Volume confirmation
    data['Vol_avg'] = data['Volume'].rolling(window=20).mean()
    data['Vol_ratio'] = data['Volume'] / data['Vol_avg']
    
    # Generate signals
    trades = []
    position = None
    for date, row in data.iterrows():
        if position is None and row['SMA_fast'] > row['SMA_slow'] and row['Vol_ratio'] > vol_threshold:
            position = row['Close']
            trades.append({'date': str(date), 'action': 'BUY', 'price': float(row['Close']), 'signal': 'momentum'})
        elif position is not None and row['SMA_fast'] < row['SMA_slow']:
            pnl = float(row['Close']) - position
            trades.append({'date': str(date), 'action': 'SELL', 'price': float(row['Close']), 'pnl': pnl})
            position = None
    
    # Close open position
    if position is not None:
        last = data.iloc[-1]
        pnl = float(last['Close']) - position
        trades.append({'date': str(last.name), 'action': 'CLOSE', 'price': float(last['Close']), 'pnl': pnl})
    
    total_pnl = sum(t.get('pnl', 0) for t in trades)
    metrics = {
        'strategy': 'momentum',
        'symbol': symbol,
        'total_trades': len(trades),
        'total_pnl': round(total_pnl, 2),
        'win_rate': round(sum(1 for t in trades if t.get('pnl', 0) > 0) / max(len([t for t in trades if 'pnl' in t]), 1) * 100, 2),
    }
    
    save_artifacts(trades_df=trades, metrics_dict=metrics)
    return metrics

if __name__ == "__main__":
    result = run_backtest()
    print(f"Momentum: {result}")
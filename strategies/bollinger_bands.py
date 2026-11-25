"""Bollinger Bands strategy using mean reversion with volatility bands."""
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

def run_backtest(symbol="RELIANCE.NS", period="1y", bb_window=20, bb_std=2, rsi_window=14):
    """Run Bollinger Bands mean reversion backtest on Indian stock."""
    data = yf.download(symbol, period=period, progress=False)
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = [c[0] for c in data.columns]
    if data.empty:
        return {"status": "error", "reason": "no data"}
    
    # Calculate Bollinger Bands
    data['SMA'] = data['Close'].rolling(window=bb_window).mean()
    data['STD'] = data['Close'].rolling(window=bb_window).std()
    data['BB_upper'] = data['SMA'] + bb_std * data['STD']
    data['BB_lower'] = data['SMA'] - bb_std * data['STD']
    
    # Calculate RSI for confirmation
    delta = data['Close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=rsi_window).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=rsi_window).mean()
    rs = gain / loss
    data['RSI'] = 100 - (100 / (1 + rs))
    
    # Bandwidth (volatility indicator)
    data['Bandwidth'] = (data['BB_upper'] - data['BB_lower']) / data['SMA']
    
    # Generate signals
    trades = []
    position = None
    for date, row in data.iterrows():
        # Buy when price touches lower band and RSI < 35
        if position is None and row['Close'] <= row['BB_lower'] and row['RSI'] < 35:
            position = row['Close']
            trades.append({'date': str(date), 'action': 'BUY', 'price': float(row['Close']), 'rsi': float(row['RSI']), 'bandwidth': float(row['Bandwidth'])})
        # Sell when price touches upper band and RSI > 65
        elif position is not None and row['Close'] >= row['BB_upper'] and row['RSI'] > 65:
            pnl = float(row['Close']) - position
            trades.append({'date': str(date), 'action': 'SELL', 'price': float(row['Close']), 'pnl': pnl, 'rsi': float(row['RSI'])})
            position = None
    
    # Close open position
    if position is not None:
        last = data.iloc[-1]
        pnl = float(last['Close']) - position
        trades.append({'date': str(last.name), 'action': 'CLOSE', 'price': float(last['Close']), 'pnl': pnl})
    
    total_pnl = sum(t.get('pnl', 0) for t in trades)
    metrics = {
        'strategy': 'bollinger_bands',
        'symbol': symbol,
        'total_trades': len(trades),
        'total_pnl': round(total_pnl, 2),
        'win_rate': round(sum(1 for t in trades if t.get('pnl', 0) > 0) / max(len([t for t in trades if 'pnl' in t]), 1) * 100, 2),
    }
    
    save_artifacts(trades_df=trades, metrics_dict=metrics)
    return metrics

if __name__ == "__main__":
    result = run_backtest()
    print(f"Bollinger Bands: {result}")
# Portfolio Pulse 📊

A real-time portfolio tracking application built with Streamlit and yfinance.

## Features

- **Multiple Portfolio Support**: Track multiple portfolios simultaneously
- **Flexible Input Methods**:
  - Manual entry with simple text format
  - CSV upload from Fidelity or Snowball
- **Real-time Data**: Fetches current prices and previous close using yfinance
- **Comprehensive Metrics**: 
  - Current Value (including cash)
  - Daily Progress ($ and % change)
  - Overall Progress (gain/loss since purchase)
- **Visual Indicators**: Green arrows for gains, red arrows for losses
- **Detailed Breakdown**: View individual stock performance in a dataframe
- **Mobile-Friendly**: Responsive design optimized for phones and tablets
- **Persistent Data**: Uses session state to maintain data during the session
- **Export/Import**: Download your portfolio configuration as JSON

## Installation

1. Install the required dependencies:
```bash
pip install -r requirements.txt
```

## Usage

1. Run the application:
```bash
streamlit run portfolio_pulse.py
```

2. In the sidebar:
   - Enter a Portfolio Name
   - Add Initial Cash amount
   - Choose input method:
     - **Manual Entry**: Enter holdings in the format: `TICKER, SHARES, COST_BASIS` (one per line)
     - **Upload File**: Upload a CSV file from Fidelity or Snowball
   - Click "Add Portfolio"

3. View your portfolio metrics and holdings breakdown in the main area

4. Download your configuration using the "Download Configuration" button to save your data

### Manual Entry
```
AAPL, 10, 150.50
MSFT, 5, 300.00
GOOGL, 3, 2800.00
TSLA, 15, 220.00
```

### CSV Upload

**Fidelity Format**: Your CSV should contain columns like:
- Symbol/Ticker
- Quantity/Shares
- Cost Basis Per Share/Average Cost

**Snowball Format**: Your CSV should contain columns like:
- Symbol/股票代码
- Shares/持仓数量
- Cost/成本价

The app will automatically detect the correct columns from your CSV file.GL, 3, 2800.00
TSLA, 15, 220.00
- **Mobile-Friendly**: The app automatically adapts to smaller screens with a responsive 2-column layout
- CSV uploads support both English and Chinese column names for international brokers
```

## Metrics Explained

- **Current Value**: Total value of all holdings at current market price + cash
- **Daily Progress**: Change from previous close to current price
- **Overall Progress**: Total gain/loss compared to your cost basis
- **Initial Investment**: Your total investment (cost basis + cash)

## Notes

- Market data is fetched in real-time using yfinance
- Prices may have a slight delay depending on the data provider
- The application uses session state, so data persists while the app is running
- Use the Download Configuration feature to save your data for future sessions

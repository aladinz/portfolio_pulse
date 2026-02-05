import streamlit as st
import yfinance as yf
import pandas as pd
import json
from datetime import datetime
import sqlite3
import os
import plotly.express as px

# Database helper functions
DB_NAME = "portfolio_data.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    # Create table with composite unique key for Date and Portfolio_Name
    c.execute('''
        CREATE TABLE IF NOT EXISTS portfolio_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT,
            portfolio_name TEXT,
            total_value REAL,
            daily_progress REAL,
            overall_progress REAL,
            UNIQUE(date, portfolio_name)
        )
    ''')
    conn.commit()
    conn.close()

def check_log_exists(portfolio_name):
    """Check if a log entry exists for today and this portfolio."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    today = datetime.now().strftime("%Y-%m-%d")
    c.execute("SELECT 1 FROM portfolio_history WHERE date = ? AND portfolio_name = ?", (today, portfolio_name))
    exists = c.fetchone() is not None
    conn.close()
    return exists

def log_progress(portfolio_name, metrics):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    # Use INSERT OR REPLACE to handle upsert logic for same-day logs
    c.execute('''
        INSERT OR REPLACE INTO portfolio_history 
        (date, portfolio_name, total_value, daily_progress, overall_progress)
        VALUES (?, ?, ?, ?, ?)
    ''', (
        datetime.now().strftime("%Y-%m-%d"),
        portfolio_name,
        metrics['total_current_value'],
        metrics['daily_change_dollar'],
        metrics['overall_change_dollar']
    ))
    conn.commit()
    conn.close()

def get_benchmark_data():
    """Fetch S&P 500 (^GSPC) daily percentage change."""
    try:
        benchmark = yf.Ticker("^GSPC")
        hist = benchmark.history(period="2d")
        if len(hist) >= 2:
            current_price = hist['Close'].iloc[-1]
            prev_price = hist['Close'].iloc[-2]
            daily_change_pct = ((current_price - prev_price) / prev_price) * 100
            return {'success': True, 'pct': daily_change_pct, 'price': current_price}
        return {'success': False, 'error': 'Insufficient benchmark data'}
    except Exception as e:
        return {'success': False, 'error': str(e)}

def get_history():
    if not os.path.exists(DB_NAME):
        return pd.DataFrame()
    conn = sqlite3.connect(DB_NAME)
    df = pd.read_sql_query("SELECT * FROM portfolio_history ORDER BY date ASC", conn)
    conn.close()
    return df

def clear_db():
    """Wipe all historical data from the database."""
    if os.path.exists(DB_NAME):
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute("DELETE FROM portfolio_history")
        conn.commit()
        conn.close()
        return True
    return False

def render_allocation_chart(selected_portfolio="All"):
    """Calculate and return asset allocation pie chart figure."""
    allocation_data = []
    
    # Collect all current holdings
    portfolios_to_process = []
    if selected_portfolio == "All":
        portfolios_to_process = list(st.session_state.portfolios.keys())
    elif selected_portfolio in st.session_state.portfolios:
        portfolios_to_process = [selected_portfolio]
    
    for p_name in portfolios_to_process:
        info = st.session_state.portfolios[p_name]
        metrics = calculate_portfolio_metrics(info['holdings'], info['initial_cash'])
            
        for item in metrics['data']:
            # Strip icon from Ticker name (e.g. "📈 AAPL" -> "AAPL")
            ticker = item['Ticker'].split(' ')[-1]
            
            # Use raw numeric values for calculation
            current_value = float(item['Current Value'])
            asset_type = item['Type']
            allocation_data.append({
                'Ticker': ticker,
                'Value': current_value,
                'Type': asset_type
            })
    
    if not allocation_data:
        return None

    df_alloc = pd.DataFrame(allocation_data)
    # Normalize types for consistent grouping
    if not df_alloc.empty:
        df_alloc['Type'] = df_alloc['Type'].str.title()
        df_grouped = df_alloc.groupby('Type')['Value'].sum().reset_index()
    else:
        return None
    
    # Custom colors: Green for Stock/ETF, Blue for Bond/Fixed, Red for Cash
    color_map = {
        'Stock': '#00CC96',
        'Etf': '#00CC96',
        'Bond': '#636EFA',
        'Fixed': '#636EFA',
        'Cash': '#EF553B'
    }
    
    fig = px.pie(
        df_grouped, 
        values='Value', 
        names='Type', 
        hole=0.6,  # Donut hole
        title=f"Composition: {selected_portfolio}",
        color='Type',
        color_discrete_map=color_map,
        template="plotly_dark"
    )
    
    fig.update_traces(textposition='inside', textinfo='percent+label')
    fig.update_layout(
        showlegend=False, 
        height=350,
        margin=dict(l=20, r=20, t=40, b=20)
    )
    
    return fig

# Initialize database
init_db()

# Page configuration
st.set_page_config(
    page_title="Portfolio Pulse",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="auto"
)

# Custom CSS for mobile responsiveness
st.markdown("""
<style>
    /* Mobile-friendly adjustments */
    @media (max-width: 768px) {
        .stMetric {
            font-size: 0.9rem;
        }
        .stMetric label {
            font-size: 0.8rem;
        }
        [data-testid="stHorizontalBlock"] {
            flex-direction: column;
        }
        .stButton button {
            width: 100%;
        }
    }
    
    /* Better spacing for metric cards */
    [data-testid="stMetricValue"] {
        font-size: 1.5rem;
    }
    
    /* Responsive dataframe */
    .dataframe {
        font-size: 0.85rem;
    }
</style>
""", unsafe_allow_html=True)

# Initialize session state for persistence
if 'portfolios' not in st.session_state:
    st.session_state.portfolios = {}

if 'uploaded_filename' not in st.session_state:
    st.session_state.uploaded_filename = ""

def is_valid_ticker(ticker):
    """Check if ticker is likely a valid stock symbol (not CUSIP or bond identifier)."""
    ticker = ticker.upper().strip()
    # Filter out obvious non-stock identifiers
    if len(ticker) > 5:  # Most stock tickers are 1-5 characters
        return False
    if any(char.isdigit() for char in ticker) and len(ticker) > 4:  # CUSIP numbers have digits
        return False
    if ticker in ['USD', 'CASH', '']:  # Cash positions
        return False
    return True

def parse_holdings(holdings_text):
    """Parse holdings text into a list of dictionaries."""
    """Format: TICKER, SHARES, COST_BASIS, [TYPE], [MANUAL_PRICE]"""
    holdings = []
    skipped = []
    lines = holdings_text.strip().split('\n')
    for line in lines:
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(',')]
        if len(parts) >= 3:
            try:
                ticker = parts[0].upper()
                shares = float(parts[1])
                cost_basis = float(parts[2])
                asset_type = parts[3].capitalize() if len(parts) > 3 else 'Stock'
                manual_price = float(parts[4]) if len(parts) > 4 and parts[4] else None
                
                # Accept all types if explicitly specified
                if len(parts) > 3 or is_valid_ticker(ticker):
                    holdings.append({
                        'ticker': ticker,
                        'shares': shares,
                        'cost_basis': cost_basis,
                        'type': asset_type,
                        'manual_price': manual_price
                    })
                else:
                    skipped.append(ticker)
            except ValueError:
                st.error(f"Invalid format in line: {line}")
    
    if skipped:
        st.sidebar.info(f"ℹ️ Skipped {len(skipped)} invalid entries")
    
    return holdings

def parse_fidelity_csv(df):
    """Parse Fidelity CSV format."""
    holdings = []
    skipped_count = 0
    try:
        # Fidelity typical columns
        symbol_col = next((c for c in df.columns if 'symbol' in c.lower() or 'ticker' in c.lower()), None)
        qty_col = next((c for c in df.columns if 'quantity' in c.lower() or 'shares' in c.lower()), None)
        
        # Priority for cost selection: Average/Per Share > Price > Total
        cost_col_candidates = [
            next((c for c in df.columns if 'average' in c.lower() and 'cost' in c.lower()), None),
            next((c for c in df.columns if 'avg' in c.lower() and 'cost' in c.lower()), None),
            next((c for c in df.columns if 'price' in c.lower() and 'last' not in c.lower()), None),
            next((c for c in df.columns if 'cost' in c.lower() and 'basis' in c.lower()), None)
        ]
        cost_col = next((c for c in cost_col_candidates if c is not None), None)
        
        value_col = next((c for c in df.columns if 'current value' in c.lower()), None)
        desc_col = next((c for c in df.columns if 'description' in c.lower()), None)

        if not symbol_col or not qty_col:
            return None, "Required columns (Symbol/Quantity) not found."

        for _, row in df.iterrows():
            try:
                ticker = str(row[symbol_col]).strip().upper()
                # Clean Fidelity symbols like SPAXX** or FDLXX**
                ticker = ticker.replace('*', '').strip()
                
                if not ticker or ticker == 'NAN' or ticker == '--' or 'TOTAL' in ticker:
                    continue
                
                # Identify classification based on Ticker or Description
                # (Fidelity's "Type" column is often just "Cash" for account status)
                desc = str(row[desc_col]).upper() if desc_col else ""
                
                is_cash_asset = False
                is_bond_asset = False
                
                # 1. Money Markets / Cash detection
                is_cash_asset = any(k in desc for k in ['MONEY MARKET', 'CASH', 'MMKT', 'FUND', 'CORE', 'MARKET']) or \
                                ticker in ['SPAXX', 'FDLXX', 'FCASH', 'CASH', 'FDRXX', 'FZFXX', 'VMFXX', 'VUSTX']
                
                # 2. Bond / Treasury / Fixed Income detection
                is_bond_asset = any(k in desc for k in ['BOND', 'TREASURY', 'TREASRY', 'FIXED INCOME', 'NOTES', 'BND', 'MUNI', 'GOVT', 'CORP', 'YIELD']) or \
                                ticker in ['SGOV', 'BND', 'BNDX', 'AGG', 'SHY', 'IEF', 'TLT', 'SHV', 'BIL', 'JNK', 'LQD', 'TIP', 'VCIT']
                
                # Set Actual Type
                if is_cash_asset: actual_type = 'Cash'
                elif is_bond_asset: actual_type = 'Bond'
                else: actual_type = 'Stock'
                
                # Numeric extraction helper
                def to_float(val):
                    if pd.isna(val) or str(val).strip() == '' or str(val).strip() == '--': return 0.0
                    cleaned = str(val).replace('$', '').replace(',', '').replace('(', '-').replace(')', '').strip()
                    try: return float(cleaned)
                    except: return 0.0

                shares = to_float(row[qty_col])
                cost_val = to_float(row[cost_col]) if cost_col else 0.0
                current_value = to_float(row[value_col]) if value_col else 0.0

                # Determine per-share cost basis
                if is_cash_asset:
                    if shares == 0 and current_value > 0:
                        shares = current_value
                    cost_basis = 1.0
                    manual_price = 1.0
                else:
                    manual_price = None
                    # If we only have 'Total Cost Basis', divide by shares
                    if cost_col and 'total' in cost_col.lower() and shares > 0:
                        cost_basis = cost_val / shares
                    else:
                        cost_basis = cost_val

                if shares > 0:
                    holdings.append({
                        'ticker': ticker,
                        'shares': shares,
                        'cost_basis': cost_basis,
                        'type': actual_type,
                        'manual_price': manual_price
                    })
                else:
                    skipped_count += 1
            except (ValueError, KeyError):
                continue
        
        return holdings, None if skipped_count == 0 else f"Processed holdings. {skipped_count} invalid rows skipped."
    except Exception as e:
        return None, f"Error parsing Fidelity CSV: {str(e)}"

def parse_snowball_csv(df):
    """Parse Snowball CSV format."""
    holdings = []
    skipped_count = 0
    try:
        # Snowball typical columns: 股票代码/Symbol, 持仓数量/Shares, 成本价/Cost
        symbol_col = None
        qty_col = None
        cost_col = None
        type_col = None
        price_col = None
        
        # Find symbol column (support English and Chinese)
        for col in df.columns:
            col_lower = col.lower().strip()
            if any(x in col_lower for x in ['symbol', 'ticker', '代码', '股票']):
                symbol_col = col
                break
        
        # Find quantity column
        for col in df.columns:
            col_lower = col.lower().strip()
            if any(x in col_lower for x in ['shares', 'quantity', 'qty', '数量', '持仓']):
                qty_col = col
                break
        
        # Find cost column
        for col in df.columns:
            col_lower = col.lower().strip()
            if any(x in col_lower for x in ['cost', 'price', 'basis', '成本', '价格']):
                cost_col = col
                break
        
        # Find type column (optional)
        for col in df.columns:
            col_lower = col.lower().strip()
            if any(x in col_lower for x in ['type', '类型', 'asset type']):
                type_col = col
                break
        
        # Find manual price column (optional)
        for col in df.columns:
            col_lower = col.lower().strip()
            if 'manual' in col_lower or '手动' in col_lower:
                price_col = col
                break
        
        if not all([symbol_col, qty_col, cost_col]):
            return None, "Could not find required columns (Symbol, Shares, Cost)"
        
        for _, row in df.iterrows():
            try:
                ticker = str(row[symbol_col]).strip().upper()
                if ticker and ticker != 'NAN' and ticker != '--':
                    shares = float(str(row[qty_col]).replace(',', ''))
                    cost_basis = float(str(row[cost_col]).replace('$', '').replace(',', '').replace('¥', ''))
                    asset_type = str(row[type_col]).capitalize() if type_col and pd.notna(row[type_col]) else 'Stock'
                    manual_price = float(str(row[price_col]).replace('$', '').replace(',', '').replace('¥', '')) if price_col and pd.notna(row[price_col]) else None
                    
                    if shares > 0:
                        if type_col or is_valid_ticker(ticker):
                            holdings.append({
                                'ticker': ticker,
                                'shares': shares,
                                'cost_basis': cost_basis,
                                'type': asset_type,
                                'manual_price': manual_price
                            })
                        else:
                            skipped_count += 1
            except (ValueError, KeyError):
                continue
        
        message = None
        if skipped_count > 0:
            message = f"Imported {len(holdings)} securities. Skipped {skipped_count} invalid entries."
        
        return holdings, message
    except Exception as e:
        return None, f"Error parsing Snowball CSV: {str(e)}"

def parse_snowball_transactions(df):
    """Parse Snowball transaction export to calculate current positions."""
    try:
        positions = {}
        manual_prices = {}
        
        for _, row in df.iterrows():
            event = row['Event']
            symbol = row['Symbol'] if pd.notna(row['Symbol']) else None
            price = float(row['Price']) if pd.notna(row['Price']) and row['Price'] != '' else 0
            quantity = float(row['Quantity']) if pd.notna(row['Quantity']) and row['Quantity'] != '' else 0
            exchange = row['Exchange'] if pd.notna(row['Exchange']) else ''
            
            if not symbol:
                continue
            
            # Track manual prices for custom holdings
            if event == 'CUSTOM_HOLDING_PRICE' and price > 0:
                manual_prices[symbol] = price
                continue
            
            # Initialize position if new
            if symbol not in positions:
                asset_type = 'Bond' if exchange == 'CUSTOM_HOLDING' else 'Stock'
                positions[symbol] = {
                    'ticker': symbol,
                    'total_shares': 0,
                    'total_cost': 0,
                    'buy_quantity': 0,
                    'type': asset_type,
                    'manual_price': None
                }
            
            # Process BUY transactions
            if event == 'BUY' and quantity > 0:
                positions[symbol]['total_shares'] += quantity
                positions[symbol]['total_cost'] += quantity * price
                positions[symbol]['buy_quantity'] += quantity
            
            # Process SELL transactions
            elif event == 'SELL' and quantity > 0:
                positions[symbol]['total_shares'] -= quantity
        
        # Calculate holdings with average cost basis
        holdings = []
        for symbol, pos in positions.items():
            if pos['total_shares'] > 0:  # Only include positions with shares
                avg_cost = pos['total_cost'] / pos['buy_quantity'] if pos['buy_quantity'] > 0 else 0
                
                # Get manual price if available
                manual_price = manual_prices.get(symbol)
                
                holdings.append({
                    'ticker': symbol,
                    'shares': pos['total_shares'],
                    'cost_basis': avg_cost,
                    'type': pos['type'],
                    'manual_price': manual_price
                })
        
        if not holdings:
            return None, "No current positions found in transaction history"
        
        message = f"Processed transaction history: Found {len(holdings)} current positions"
        return holdings, message
        
    except Exception as e:
        return None, f"Error parsing Snowball transactions: {str(e)}"

def parse_uploaded_file(uploaded_file, file_format):
    """Parse uploaded CSV file based on format."""
    try:
        df = pd.read_csv(uploaded_file)
        
        if file_format == "Fidelity":
            return parse_fidelity_csv(df)
        elif file_format == "Snowball":
            # Check if it's a transaction export (has 'Event' column) or holdings export
            if 'Event' in df.columns:
                return parse_snowball_transactions(df)
            else:
                return parse_snowball_csv(df)
        else:
            return None, "Unknown format"
    except Exception as e:
        return None, f"Error reading file: {str(e)}"

@st.cache_data(ttl=600)
def fetch_stock_data(ticker):
    """Fetch current price and previous close for a ticker."""
    try:
        stock = yf.Ticker(ticker)
        info = stock.history(period="2d")
        if len(info) >= 1:
            current_price = info['Close'].iloc[-1]
            previous_close = info['Close'].iloc[-2] if len(info) >= 2 else current_price
            return {
                'current_price': current_price,
                'previous_close': previous_close,
                'success': True
            }
        else:
            return {'success': False, 'error': 'No data available'}
    except Exception as e:
        return {'success': False, 'error': str(e)}

def get_asset_value(holding):
    """Get asset value based on type - live price for stocks/ETFs, manual for bonds/fixed."""
    asset_type = holding.get('type', 'Stock')
    manual_price = holding.get('manual_price')
    ticker = holding['ticker']
    
    # For bonds, fixed income, or cash with manual price
    if asset_type.lower() in ['bond', 'fixed', 'fixed income', 'cash'] and manual_price is not None:
        return {
            'current_price': manual_price,
            'previous_close': manual_price,
            'success': True,
            'is_manual': True
        }
    
    # For stocks/ETFs or any asset without manual price, try yfinance
    if asset_type.lower() in ['stock', 'etf', 'equity']:
        result = fetch_stock_data(ticker)
        if result['success']:
            result['is_manual'] = False
            return result
        # If yfinance fails and we have manual price, use it
        elif manual_price is not None:
            return {
                'current_price': manual_price,
                'previous_close': manual_price,
                'success': True,
                'is_manual': True,
                'fallback': True
            }
        else:
            result['is_manual'] = False
            result['needs_manual'] = True
            return result
    
    # Default: try yfinance first
    result = fetch_stock_data(ticker)
    if result['success']:
        result['is_manual'] = False
        return result
    elif manual_price is not None:
        return {
            'current_price': manual_price,
            'previous_close': manual_price,
            'success': True,
            'is_manual': True
        }
    else:
        result['is_manual'] = False
        result['needs_manual'] = True
        return result

def calculate_portfolio_metrics(holdings, initial_cash):
    """Calculate all portfolio metrics."""
    portfolio_data = []
    total_current_value = 0
    total_cost_basis = 0
    total_daily_change = 0
    failed_tickers = []
    manual_price_requests = {}
    
    # 1. Add Initial Cash as a stable asset
    if initial_cash > 0:
        portfolio_data.append({
            'Ticker': '🏦 CASH',
            'Type': 'Cash',
            'Shares': 1.0,
            'Cost Basis': initial_cash,
            'Current Price': initial_cash,
            'Current Value': initial_cash,
            'Daily Change ($)': 0.0,
            'Daily Change (%)': 0.0,
            'Overall Change ($)': 0.0,
            'Overall Change (%)': 0.0,
            'Tracking': 'Static'
        })
        total_current_value += initial_cash
        total_cost_basis += initial_cash
    
    # Fetch benchmark data
    benchmark = get_benchmark_data()
    if not benchmark['success']:
        st.sidebar.warning(f"⚠️ Benchmark fetch failed: {benchmark.get('error', 'Unknown error')}")
    benchmark_pct = benchmark['pct'] if benchmark['success'] else 0
    
    for holding in holdings:
        ticker = holding['ticker']
        shares = holding['shares']
        cost_basis = holding['cost_basis']
        asset_type = holding.get('type', 'Stock')
        
        # Get asset value (conditional fetching)
        asset_data = get_asset_value(holding)
        
        if asset_data['success']:
            current_price = asset_data['current_price']
            previous_close = asset_data['previous_close']
            is_manual = asset_data.get('is_manual', False)
            
            # Calculate metrics
            current_value = shares * current_price
            cost_value = shares * cost_basis
            daily_change_dollar = shares * (current_price - previous_close)
            daily_change_percent = ((current_price - previous_close) / previous_close) * 100 if previous_close != 0 else 0
            overall_change_dollar = current_value - cost_value
            overall_change_percent = ((current_value - cost_value) / cost_value) * 100 if cost_value != 0 else 0
            
            # Determine icon based on type and tracking method
            if asset_type.lower() in ['bond', 'fixed', 'fixed income']:
                icon = '🏦'
            elif is_manual:
                icon = '📝'
            else:
                icon = '📈'
            
            # Ensure values are rounded for safety
            shares = round(float(shares), 4)
            cost_basis = round(float(cost_basis), 2)
            current_price = round(float(current_price), 2)
            current_value = round(float(current_value), 2)
            daily_change_dollar = round(float(daily_change_dollar), 2)
            daily_change_percent = round(float(daily_change_percent), 2)
            overall_change_dollar = round(float(overall_change_dollar), 2)
            overall_change_percent = round(float(overall_change_percent), 2)
            
            portfolio_data.append({
                'Ticker': f"{icon} {ticker}",
                'Type': asset_type,
                'Shares': shares,
                'Cost Basis': cost_basis,
                'Current Price': current_price,
                'Current Value': current_value,
                'Daily Change ($)': daily_change_dollar,
                'Daily Change (%)': daily_change_percent,
                'Overall Change ($)': overall_change_dollar,
                'Overall Change (%)': overall_change_percent,
                'Tracking': 'Manual' if is_manual else 'Live'
            })
            
            total_current_value += current_value
            total_cost_basis += cost_value
            total_daily_change += daily_change_dollar
        elif asset_data.get('needs_manual'):
            # Track tickers that need manual price input
            manual_price_requests[ticker] = holding
        else:
            failed_tickers.append(ticker)
            
    # Calculate overall metrics
    overall_change_dollar = total_current_value - total_cost_basis
    overall_change_percent = ((total_current_value - total_cost_basis) / total_cost_basis) * 100 if total_cost_basis != 0 else 0
    daily_change_percent = (total_daily_change / (total_current_value - total_daily_change)) * 100 if (total_current_value - total_daily_change) != 0 else 0
    
    # Calculate Relative Performance
    relative_performance = daily_change_percent - benchmark_pct
    
    return {
        'data': portfolio_data,
        'total_current_value': total_current_value,
        'total_cost_basis': total_cost_basis,
        'daily_change_dollar': total_daily_change,
        'daily_change_percent': daily_change_percent,
        'overall_change_dollar': overall_change_dollar,
        'overall_change_percent': overall_change_percent,
        'failed_tickers': failed_tickers,
        'manual_price_requests': manual_price_requests,
        'benchmark_pct': benchmark_pct,
        'relative_performance': relative_performance
    }

# Automated Daily Logging Logic (Background/Startup)
if st.session_state.portfolios:
    for p_name, p_info in st.session_state.portfolios.items():
        if not check_log_exists(p_name):
            # Calculate metrics silently to log
            # This triggers on app startup/refresh if no log exists for today
            m = calculate_portfolio_metrics(p_info['holdings'], p_info['initial_cash'])
            log_progress(p_name, m)

# Main Application Layout
st.title("📊 Portfolio Pulse")

# Sidebar for data entry
st.sidebar.header("📝 Portfolio Entry")

# Input method selection
input_method = st.sidebar.radio(
    "Input Method",
    ["📝 Manual Entry", "📤 Upload File"],
    horizontal=False
)

# Variable to hold data before adding
holdings_to_add = []

if input_method == "📝 Manual Entry":
    holdings_text = st.sidebar.text_area(
        "Enter Holdings",
        placeholder="AAPL, 10, 150.50, Stock\nMSFT, 5, 300.00, ETF\nBOND123, 100, 98.50, Bond, 99.25",
        height=150,
        help="Format: TICKER, SHARES, COST_BASIS, [TYPE], [MANUAL_PRICE]\nTypes: Stock, ETF, Bond, Fixed",
        key="manual_holdings"
    )
    if holdings_text:
        holdings_to_add = parse_holdings(holdings_text)
else:
    st.sidebar.markdown("##### Upload CSV File")
    file_format = st.sidebar.selectbox(
        "Select Format",
        ["Fidelity", "Snowball"],
        help="Choose your broker's CSV format"
    )
    
    uploaded_file = st.sidebar.file_uploader(
        "Choose CSV file",
        type=['csv'],
        key="portfolio_upload",
        help=f"Upload your {file_format} portfolio CSV file"
    )
    
    if uploaded_file is not None:
        # Check if we need to auto-suggest a name
        if st.session_state.uploaded_filename != uploaded_file.name:
            st.session_state.uploaded_filename = uploaded_file.name
            # Set a default name based on file (removing .csv)
            auto_name = uploaded_file.name.rsplit('.', 1)[0].replace('_', ' ').replace('-', ' ').title()
            # Always update if it's a brand new file upload
            st.session_state.p_name_input = auto_name

        holdings_to_add, message = parse_uploaded_file(uploaded_file, file_format)
        if message and not holdings_to_add:
            st.sidebar.error(f"❌ {message}")
            holdings_to_add = []
        elif holdings_to_add:
            st.sidebar.success(f"✅ Found {len(holdings_to_add)} stock holdings in file")
            if message:
                st.sidebar.info(f"ℹ️ {message}")

portfolio_name = st.sidebar.text_input(
    "Portfolio Name", 
    placeholder="e.g., Growth Portfolio",
    key="p_name_input"
)
initial_cash = st.sidebar.number_input("Initial Cash ($)", min_value=0.0, value=0.0, step=100.0)

# Preview for Uploaded File (if any)
if input_method == "📤 Upload File" and holdings_to_add:
    with st.sidebar.expander("Preview Holdings"):
        for h in holdings_to_add:
            st.text(f"{h['ticker']}: {h['shares']} @ ${h['cost_basis']:.2f}")

col1, col2 = st.sidebar.columns(2)
with col1:
    add_portfolio = st.button("➕ Add Portfolio", use_container_width=True)
with col2:
    clear_all = st.button("🗑️ Clear All", use_container_width=True)

# Add portfolio to session state
if add_portfolio:
    if portfolio_name and holdings_to_add:
        st.session_state.portfolios[portfolio_name] = {
            'holdings': holdings_to_add,
            'initial_cash': initial_cash,
            'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        # Log immediately on first addition
        metrics = calculate_portfolio_metrics(holdings_to_add, initial_cash)
        log_progress(portfolio_name, metrics)
        st.sidebar.success(f"✅ Portfolio '{portfolio_name}' added!")
    else:
        st.sidebar.warning("⚠️ Please enter Portfolio Name and add holdings.")

# Clear all portfolios
if clear_all:
    st.session_state.portfolios = {}
    st.sidebar.success("🗑️ All portfolios cleared!")
    st.rerun()

tab1, tab2 = st.tabs(["📈 Real-time Dashboard", "📜 Executive Summary"])

with tab1:
    # Display portfolios
    if st.session_state.portfolios:
        # Download configuration button
        st.sidebar.markdown("---")
        config_data = {
            'portfolios': st.session_state.portfolios,
            'exported_at': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        config_json = json.dumps(config_data, indent=2)
        st.sidebar.download_button(
            label="💾 Download Configuration",
            data=config_json,
            file_name=f"portfolio_pulse_config_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
            mime="application/json",
            use_container_width=True
        )
        
        # Display each portfolio
        for portfolio_name, portfolio_info in st.session_state.portfolios.items():
            st.markdown("---")
            st.subheader(f"💼 {portfolio_name}")
            st.caption(f"Added: {portfolio_info['timestamp']}")
            
            # Calculate metrics
            metrics = calculate_portfolio_metrics(
                portfolio_info['holdings'],
                portfolio_info['initial_cash']
            )
            
            # Silent Background Logging (Auto-Upsert)
            log_progress(portfolio_name, metrics)
            
            # Display metric cards in columns (mobile-responsive)
            # Using 3 columns for even alignment with the performance row below
            m_col1, m_col2, m_col3 = st.columns(3)
            
            with m_col1:
                st.metric(
                    label="Current Value",
                    value=f"${metrics['total_current_value']:,.2f}",
                    delta=None
                )
            
            with m_col2:
                st.metric(
                    label="Initial Investment",
                    value=f"${metrics['total_cost_basis']:,.2f}",
                    delta=None
                )
            
            # Performance Row (3-column layout)
            col3, col4, col5 = st.columns(3)
            
            with col3:
                daily_arrow = "🟢 ↗" if metrics['daily_change_dollar'] >= 0 else "🔴 ↘"
                st.metric(
                    label=f"Daily Progress {daily_arrow}",
                    value=f"${metrics['daily_change_dollar']:,.2f}",
                    delta=f"{metrics['daily_change_percent']:.2f}%"
                )
            
            with col4:
                overall_arrow = "🟢 ↗" if metrics['overall_change_dollar'] >= 0 else "🔴 ↘"
                st.metric(
                    label=f"Overall Progress {overall_arrow}",
                    value=f"${metrics['overall_change_dollar']:,.2f}",
                    delta=f"{metrics['overall_change_percent']:.2f}%"
                )

            with col5:
                rel_perf = metrics['relative_performance']
                rel_color = "🟢" if rel_perf >= 0 else "🔴"
                st.metric(
                    label=f"vs S&P 500 {rel_color}",
                    value=f"{metrics['benchmark_pct']:.2f}%",
                    delta=f"{rel_perf:+.2f}%",
                    delta_color="normal"
                )

            # Manual Sync Button (Backup)
            if st.button(f"🔄 Manual Sync ({portfolio_name})", key=f"log_{portfolio_name}"):
                log_progress(portfolio_name, metrics)
                st.success(f"✅ Portfolio data synced to database!")
            
            # Show manual price input for tickers that need it
            if metrics.get('manual_price_requests'):
                st.warning(f"⚠️ {len(metrics['manual_price_requests'])} ticker(s) need manual price entry")
                with st.expander("📝 Enter Manual Prices", expanded=True):
                    st.caption("These tickers could not be fetched from yfinance. Please enter current prices manually:")
                    
                    manual_prices_updated = False
                    for ticker, holding in metrics['manual_price_requests'].items():
                        col_a, col_b = st.columns([2, 1])
                        with col_a:
                            st.text(f"{ticker} ({holding.get('type', 'Stock')})")
                        with col_b:
                            manual_price = st.number_input(
                                f"Price for {ticker}",
                                min_value=0.0,
                                value=holding['cost_basis'],
                                step=0.01,
                                key=f"manual_{portfolio_name}_{ticker}",
                                label_visibility="collapsed"
                            )
                            if manual_price != holding['cost_basis']:
                                # Update the holding with manual price
                                for h in st.session_state.portfolios[portfolio_name]['holdings']:
                                    if h['ticker'] == ticker:
                                        h['manual_price'] = manual_price
                                        manual_prices_updated = True
                    
                    if manual_prices_updated:
                        if st.button(f"🔄 Refresh {portfolio_name}", key=f"refresh_{portfolio_name}"):
                            st.rerun()
            
            # Show failed tickers if any
            if metrics.get('failed_tickers'):
                with st.expander(f"⚠️ {len(metrics['failed_tickers'])} ticker(s) failed to load"):
                    st.caption("These tickers could not be fetched and have no manual price:")
                    st.write(", ".join(metrics['failed_tickers']))
            
            # Display holdings dataframe
            if metrics['data']:
                st.markdown("##### 📈 Holdings Breakdown")
                df = pd.DataFrame(metrics['data'])
                
                # Explicitly cast to numeric to ensure formatting works
                numeric_mapping = {
                    "Shares": "%d", # Generic number
                    "Cost Basis": "$%,.2f",
                    "Current Price": "$%,.2f",
                    "Current Value": "$%,.2f",
                    "Daily Change ($)": "$%,.2f",
                    "Daily Change (%)": "%.2f%%",
                    "Overall Change ($)": "$%,.2f",
                    "Overall Change (%)": "%.2f%%"
                }

                for col in numeric_mapping.keys():
                    if col in df.columns:
                        df[col] = pd.to_numeric(df[col], errors='coerce')

                # Final rounding failsafe
                df = df.round(2)

                st.dataframe(
                    df, 
                    use_container_width=True, 
                    hide_index=True,
                    column_config={
                        "Shares": st.column_config.NumberColumn(format="%,.2f"),
                        "Cost Basis": st.column_config.NumberColumn("Cost Basis ($)", format="$%,.2f"),
                        "Current Price": st.column_config.NumberColumn("Current Price ($)", format="$%,.2f"),
                        "Current Value": st.column_config.NumberColumn("Current Value ($)", format="$%,.2f"),
                        "Daily Change ($)": st.column_config.NumberColumn(format="$%,.2f"),
                        "Daily Change (%)": st.column_config.NumberColumn(format="%.2f%%"),
                        "Overall Change ($)": st.column_config.NumberColumn(format="$%,.2f"),
                        "Overall Change (%)": st.column_config.NumberColumn(format="%.2f%%"),
                    }
                )
            
            # Remove portfolio button
            if st.button(f"🗑️ Remove {portfolio_name}", key=f"remove_{portfolio_name}"):
                del st.session_state.portfolios[portfolio_name]
                st.rerun()
    else:
        if holdings_to_add:
            st.info("💡 **Ready to add!** You've uploaded holdings, now enter a **Portfolio Name** in the sidebar and click **Add Portfolio** to view your dashboard.")
            
            with st.expander("🔍 Preview Staged Holdings", expanded=True):
                st.write(f"**Broker Format:** {file_format if input_method == '📤 Upload File' else 'Manual'}")
                st.write(f"**Total Securities:** {len(holdings_to_add)}")
                
                # Format the preview dataframe for a professional look
                preview_df = pd.DataFrame(holdings_to_add)[['ticker', 'shares', 'cost_basis', 'type']]
                
                # Explicitly cast to numeric to ensure formatting works
                preview_df['shares'] = pd.to_numeric(preview_df['shares'], errors='coerce').fillna(0)
                preview_df['cost_basis'] = pd.to_numeric(preview_df['cost_basis'], errors='coerce').fillna(0)
                
                # Calculate Total Value at Cost
                preview_df['Total Value ($)'] = preview_df['shares'] * preview_df['cost_basis']
                
                # Rename columns for the display to ensure config matches exactly
                preview_df = preview_df.rename(columns={
                    'ticker': 'Ticker',
                    'shares': 'Shares',
                    'cost_basis': 'Cost Basis ($)',
                    'type': 'Asset Type'
                })
                
                # Reorder columns
                preview_df = preview_df[['Ticker', 'Shares', 'Cost Basis ($)', 'Total Value ($)', 'Asset Type']]
                
                st.dataframe(
                    preview_df,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Shares": st.column_config.NumberColumn(format="%,.2f"),
                        "Cost Basis ($)": st.column_config.NumberColumn(format="$%,.2f"),
                        "Total Value ($)": st.column_config.NumberColumn(format="$%,.2f"),
                    }
                )
        else:
            st.info("👈 Add a portfolio using the sidebar to get started!")
        
        # Show example
        with st.expander("📖 How to use"):
            st.markdown("""
            **Step 1:** Enter a Portfolio Name (e.g., "Growth Portfolio")
            
            **Step 2:** Enter your initial cash amount
            
            **Step 3:** Add your holdings either by:
            
            - **Manual Entry** - Enter in the text area using this format:
            ```
            TICKER, SHARES, COST_BASIS, [TYPE], [MANUAL_PRICE]
            ```
            Example:
            ```
            AAPL, 10, 150.50, Stock
            MSFT, 5, 300.00, ETF
            BOND123, 100, 98.50, Bond, 99.25
            CUSIP456, 50, 100.00, Fixed, 101.50
            ```
            
            **Asset Types:**
            - 📈 **Stock/ETF**: Live tracking via yfinance
            - 🏦 **Bond/Fixed**: Manual price tracking
            - 📝 Manual prices can be provided for any asset
            
            - **Upload File** - Upload a CSV file from Fidelity or Snowball
              - Optional columns: Type, Manual_Price
            
            **Step 4:** Click "Add Portfolio" to track it
            
            **Step 5:** Download your configuration to save your data for later!
            """)


with tab2:
    st.header("📈 Executive Summary")
    
    history_df = get_history()
    
    if st.session_state.portfolios or not history_df.empty:
        # Dashboard Filters
        f_col1, f_col2 = st.columns(2)
        with f_col1:
            # Combined list of portfolios from history and session
            p_names = set()
            if not history_df.empty: p_names.update(history_df['portfolio_name'].unique())
            if st.session_state.portfolios: p_names.update(st.session_state.portfolios.keys())
            
            portfolios = ["All"] + sorted(list(p_names))
            selected_portfolio = st.selectbox("Select Portfolio View", portfolios, key="exec_p_filter")
        
        with f_col2:
            if not history_df.empty:
                min_d = datetime.strptime(history_df['date'].min(), "%Y-%m-%d")
                max_d = datetime.strptime(history_df['date'].max(), "%Y-%m-%d")
                d_range = st.date_input("Select Date Range", value=(min_d, max_d))
                start_date = d_range[0] if len(d_range) > 0 else min_d
                end_date = d_range[1] if len(d_range) > 1 else max_d
            else:
                st.info("No historical data to filter by date yet.")
                start_date, end_date = None, None

        st.markdown("---")
        
        # Dashboard Row: Line Chart + Donut Chart
        chart_col, alloc_col = st.columns([2, 1])
        
        with chart_col:
            st.subheader("Performance Trend")
            if not history_df.empty:
                # Filter history for line chart
                if selected_portfolio != "All":
                    filtered_df = history_df[history_df['portfolio_name'] == selected_portfolio]
                else:
                    filtered_df = history_df.groupby('date').agg({'total_value': 'sum'}).reset_index()
                
                if start_date and end_date:
                    filtered_df['date_obj'] = pd.to_datetime(filtered_df['date'])
                    mask = (filtered_df['date_obj'] >= pd.Timestamp(start_date)) & (filtered_df['date_obj'] <= pd.Timestamp(end_date))
                    display_df = filtered_df.loc[mask].copy()
                else:
                    display_df = filtered_df
                
                if not display_df.empty:
                    chart_prepare = display_df.copy()
                    chart_prepare['Date'] = pd.to_datetime(chart_prepare['date'])
                    chart_data = chart_prepare.set_index('Date')[['total_value']]
                    chart_data.columns = ['Total Value ($)']
                    
                    if len(chart_data) == 1:
                        st.bar_chart(chart_data)
                    else:
                        st.area_chart(chart_data)
                else:
                    st.info("No historical records matching this filter.")
            else:
                st.info("Logging your first daily progress will populate this chart.")
                
        with alloc_col:
            st.subheader("Composition")
            if st.session_state.portfolios:
                # Assets must be in session state for donut chart
                fig = render_allocation_chart(selected_portfolio)
                if fig:
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info("No current holdings to show.")
            else:
                st.info("Add holdings to see allocation.")

        st.markdown("---")
        
        # 3. Performance Summary & Table (Full Width)
        if not history_df.empty and 'display_df' in locals() and not display_df.empty:
            st.subheader("Statistical Summary")
            s_col1, s_col2, s_col3, s_col4 = st.columns(4)
            
            # Using cumulative progress for more meaningful summary
            last_val = display_df['total_value'].iloc[-1]
            total_gain = display_df['overall_progress'].iloc[-1]
            
            # Change since start of current filtered view
            first_val = display_df['total_value'].iloc[0]
            period_change = last_val - first_val
            
            # Calculate cost basis to get accurate percentage
            cost_basis = last_val - total_gain
            total_gain_pct = (total_gain / cost_basis) * 100 if cost_basis != 0 else 0
            
            summary_benchmark = get_benchmark_data()
            bench_val = f"{summary_benchmark['pct']:.2f}%" if summary_benchmark['success'] else "N/A"
            bench_delta = f"{(total_gain_pct - summary_benchmark['pct']):+.2f}%" if summary_benchmark['success'] else None

            s_col1.metric("Current Value", f"${last_val:,.2f}")
            s_col2.metric("Total Gain/Loss ($)", f"${total_gain:,.2f}", delta=f"${period_change:,.2f} (period)")
            s_col3.metric("Total Gain/Loss (%)", f"{total_gain_pct:.2f}%")
            s_col4.metric("vs S&P 500", bench_val, delta=bench_delta)
            
            # Historical Table
            st.subheader("Historical Records")
            history_display = display_df.copy()
            
            # 1. First ensure columns are numeric
            num_cols = ['total_value', 'daily_progress', 'overall_progress']
            for col in num_cols:
                if col in history_display.columns:
                    history_display[col] = pd.to_numeric(history_display[col], errors='coerce')
            
            # 2. Then round
            history_display = history_display.round(2)
            
            # 3. Handle Aggregated View columns
            if selected_portfolio == "All":
                history_display['portfolio_name'] = 'Total Portfolio'
            
            # 4. Filter and Rename for display
            display_cols = ['date', 'portfolio_name', 'total_value']
            if 'daily_progress' in history_display.columns: display_cols.append('daily_progress')
            if 'overall_progress' in history_display.columns: display_cols.append('overall_progress')
            
            history_display = history_display[display_cols].rename(columns={
                'date': 'Date',
                'portfolio_name': 'Portfolio',
                'total_value': 'Total Value ($)',
                'daily_progress': 'Daily Change ($)',
                'overall_progress': 'Overall Gain/Loss ($)'
            })
            
            st.dataframe(
                history_display,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Total Value ($)": st.column_config.NumberColumn(format="$%,.2f"),
                    "Daily Change ($)": st.column_config.NumberColumn(format="$%,.2f"),
                    "Overall Gain/Loss ($)": st.column_config.NumberColumn(format="$%,.2f")
                }
            )
            
            # Export to CSV
            csv = display_df.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="📥 Export History to CSV",
                data=csv,
                file_name=f"portfolio_history_{datetime.now().strftime('%Y%m%d')}.csv",
                mime='text/csv',
            )
    else:
        st.info("Start by adding a portfolio in the Dashboard to see your executive summary.")

    # Developer / Maintenance Section
    st.markdown("---")
    with st.expander("⚠️ Danger Zone (Reset Application)"):
        st.write("This action will permanently delete all historical data from the database.")
        if st.checkbox("Yes, I want to clear all historical records"):
            if st.button("Clear Database History", type="primary"):
                clear_db()
                st.success("Database cleared successfully!")
                st.rerun()

# Footer
st.markdown("---")
st.caption("📊 Portfolio Pulse | Built with Streamlit & yfinance | Real-time market data")

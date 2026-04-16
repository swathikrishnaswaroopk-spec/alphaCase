"""
=================================================================================
GREEN VERTICAL LINE SCANNER - Daily Timeframe
=================================================================================
Detects ONLY green vertical line signals based on your TradingView indicator logic:
- Two continuous momentum signals above SMA
- Black line candle (6 bars before) is GREEN (bullish)
- Max 3 red candles between black and vertical line
- At least one RS Rating signal (crosses 70) between lines
=================================================================================
"""

from fyers_apiv3 import fyersModel
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import pytz
import time
from typing import Optional, Dict, List
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

# Mount Google Drive (optional)
try:
    from google.colab import drive
    drive.mount('/content/drive')
except:
    pass

# ============================================================
# GREEN VERTICAL LINE SCANNER CLASS
# ============================================================

class GreenVerticalLineScanner:
    def __init__(self, fyers_client, batch_size: int = 10, max_workers: int = 3):
        self.fyers = fyers_client
        self.batch_size = batch_size
        self.max_workers = max_workers
        self.print_lock = Lock()

        # Timeframe
        self.resolution = "D"  # Daily
        self.lookback_days = 90

        # Momentum Parameters (from your Pine Script)
        self.bb_length = 20
        self.bb_mult = 2.0
        self.kc_length = 20
        self.kc_mult = 1.5
        self.ema_period = 50
        self.ema21_period = 21

        # BTST Parameters
        self.rsi_period = 9
        self.sma_period = 9
        self.lower_limit_rsi = 40
        self.upper_limit_rsi = 70

        # RS Rating Parameters
        self.rs_threshold = 70

        # Entry Tracking Parameters
        self.black_line_offset = 6  # 6 candles before vertical line
        self.max_red_candles = 3

        self.ist_tz = pytz.timezone('Asia/Kolkata')

        self.all_results = []
        self.green_line_signals = []
        self.errors = []

    def safe_print(self, message: str):
        with self.print_lock:
            print(message)

    def get_historical_data(self, symbol: str, days_back: int = 90) -> Optional[pd.DataFrame]:
        """Fetch historical data"""
        try:
            end_date = datetime.now(self.ist_tz)
            start_date = end_date - timedelta(days=days_back + 150)

            data = {
                "symbol": f"NSE:{symbol}-EQ",
                "resolution": "D",
                "date_format": "0",
                "range_from": int(start_date.timestamp()),
                "range_to": int(end_date.timestamp()),
                "cont_flag": "1"
            }

            response = self.fyers.history(data=data)
            if response.get('s') != 'ok' or not response.get('candles'):
                return None

            df = pd.DataFrame(response['candles'],
                            columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['datetime'] = pd.to_datetime(df['timestamp'], unit='s')
            df['datetime'] = df['datetime'].dt.tz_localize('UTC').dt.tz_convert('Asia/Kolkata')
            df['date'] = df['datetime'].dt.date

            return df

        except Exception as e:
            return None

    def calculate_rsi(self, data: pd.Series, period: int = 9) -> pd.Series:
        """Calculate RSI"""
        delta = data.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        rsi = 100 - (100 / (1 + rs))
        return rsi

    def calculate_true_range(self, df: pd.DataFrame) -> pd.Series:
        """Calculate True Range"""
        tr1 = df['high'] - df['low']
        tr2 = abs(df['high'] - df['close'].shift(1))
        tr3 = abs(df['low'] - df['close'].shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr

    def calculate_bollinger_bands(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate Bollinger Bands"""
        basis = df['close'].rolling(window=self.bb_length).mean()
        std = df['close'].rolling(window=self.bb_length).std()
        df['bb_upper'] = basis + (std * self.bb_mult)
        df['bb_lower'] = basis - (std * self.bb_mult)
        df['bb_basis'] = basis
        return df

    def calculate_keltner_channels(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate Keltner Channels"""
        ma = df['close'].rolling(window=self.kc_length).mean()
        tr = self.calculate_true_range(df)
        rangema = tr.rolling(window=self.kc_length).mean()

        df['kc_upper'] = ma + rangema * self.kc_mult
        df['kc_lower'] = ma - rangema * self.kc_mult
        df['kc_ma'] = ma
        return df

    def calculate_linear_regression(self, data: pd.Series, length: int) -> pd.Series:
        """Calculate linear regression"""
        result = pd.Series(index=data.index, dtype=float)

        for i in range(length - 1, len(data)):
            y = data.iloc[i - length + 1:i + 1].values
            x = np.arange(length)

            A = np.vstack([x, np.ones(len(x))]).T
            m, b = np.linalg.lstsq(A, y, rcond=None)[0]

            result.iloc[i] = m * (length - 1) + b

        return result

    def calculate_rs_rating(self, df: pd.DataFrame) -> pd.Series:
        """
        Calculate RS Rating (Relative Strength Rating)
        Based on 3, 6, 9, and 12 month performance
        """
        # 3 month (13 weeks) - 40% weight
        three_month_rs = 0.4 * (df['close'] / df['close'].shift(13))

        # 6 month (26 weeks) - 20% weight
        six_month_rs = 0.2 * (df['close'] / (df['close'].shift(26) * 2))

        # 9 month (39 weeks) - 20% weight
        nine_month_rs = 0.2 * (df['close'] / (df['close'].shift(39) * 3))

        # 12 month (52 weeks) - 20% weight
        twelve_month_rs = 0.2 * (df['close'] / (df['close'].shift(52) * 4))

        # Calculate RS Rating (0-100 scale)
        rs_rating = (three_month_rs + six_month_rs + nine_month_rs + twelve_month_rs) * 100

        return rs_rating

    def detect_green_vertical_lines(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Detect GREEN vertical line signals
        """
        # Calculate RSI and SMA
        df['rsi'] = self.calculate_rsi(df['close'], self.rsi_period)
        df['sma'] = df['close'].rolling(window=self.sma_period).mean()
        df['ema'] = df['close'].ewm(span=self.ema_period, adjust=False).mean()
        df['ema21'] = df['close'].ewm(span=self.ema21_period, adjust=False).mean()

        # Calculate Bollinger & Keltner
        df = self.calculate_bollinger_bands(df)
        df = self.calculate_keltner_channels(df)

        # Squeeze detection
        df['sqzOn'] = (df['bb_lower'] > df['kc_lower']) & (df['bb_upper'] < df['kc_upper'])
        df['sqzOff'] = (df['bb_lower'] < df['kc_lower']) & (df['bb_upper'] > df['kc_upper'])

        # Momentum value calculation
        highest_high = df['high'].rolling(window=self.kc_length).max()
        lowest_low = df['low'].rolling(window=self.kc_length).min()
        sma_close = df['close'].rolling(window=self.kc_length).mean()
        avg_val = (highest_high + lowest_low) / 2
        avg_final = (avg_val + sma_close) / 2

        df['val'] = self.calculate_linear_regression(df['close'] - avg_final, self.kc_length)

        # Slope calculation
        df['slope'] = df['val'] - df['val'].shift(2)
        df['emaSlope'] = df['ema'] - df['ema'].shift(1)

        # Crossover detection
        df['slope_sign'] = np.sign(df['slope'])
        df['crossover'] = (df['slope_sign'] > 0) & (df['slope_sign'].shift(1) <= 0)

        # MOMENTUM BUY SIGNAL (green label)
        df['momentum_signal'] = (df['crossover'] &
                                (df['close'] > df['ema']) &
                                (df['emaSlope'] > 0))

        # Calculate RS Rating
        df['rs_rating'] = self.calculate_rs_rating(df)

        # RS Buy Signal (crosses above threshold)
        df['rs_buy_signal'] = (df['rs_rating'].shift(1) < self.rs_threshold) & (df['rs_rating'] >= self.rs_threshold)

        # Detect if candle is red (bearish)
        df['is_red_candle'] = df['close'] < df['open']

        # ========== GREEN VERTICAL LINE LOGIC ==========
        df['green_vertical_line'] = False
        df['entry_active'] = False
        df['closed_below_sma'] = False

        entry_active = False
        entry_bar = None
        closed_below_sma = False

        for i in range(len(df)):
            # Check if current candle closes below SMA
            if df.loc[i, 'close'] < df.loc[i, 'sma']:
                closed_below_sma = True
                entry_active = False

            # Momentum signal detected
            if df.loc[i, 'momentum_signal']:
                if entry_active and not closed_below_sma:
                    # This is a SECOND momentum signal while in entry
                    # Check conditions for GREEN vertical line

                    black_line_idx = i - self.black_line_offset

                    if black_line_idx >= 0:
                        # 1. Check if black line candle is GREEN (bullish)
                        black_line_is_green = df.loc[black_line_idx, 'close'] >= df.loc[black_line_idx, 'open']

                        # 2. Count red candles between black line and current bar (inclusive)
                        red_candle_count = 0
                        for j in range(black_line_idx, i + 1):
                            if df.loc[j, 'is_red_candle']:
                                red_candle_count += 1

                        # 3. Check if there's at least one RS buy signal between black and vertical line
                        has_rs_signal = False
                        for j in range(black_line_idx, i + 1):
                            if df.loc[j, 'rs_buy_signal']:
                                has_rs_signal = True
                                break

                        # GREEN LINE CONDITIONS:
                        # - Black line candle is GREEN
                        # - Red candles <= max_red_candles
                        # - Has at least one RS signal
                        if black_line_is_green and red_candle_count <= self.max_red_candles and has_rs_signal:
                            df.loc[i, 'green_vertical_line'] = True

                # Start new entry tracking
                entry_active = True
                entry_bar = i
                closed_below_sma = False

            df.loc[i, 'entry_active'] = entry_active
            df.loc[i, 'closed_below_sma'] = closed_below_sma

        return df

    def analyze_symbol(self, symbol: str, batch_num: int = 0, symbol_num: int = 0) -> Dict:
        """Analyze single symbol for green vertical line signals"""
        try:
            df = self.get_historical_data(symbol, days_back=self.lookback_days)

            if df is None or len(df) < 60:
                error_result = {"symbol": symbol, "error": "Insufficient data"}
                self.errors.append(error_result)
                return error_result

            # Detect signals
            df = self.detect_green_vertical_lines(df)

            # Find green vertical line signals
            green_signals = df[df['green_vertical_line'] == True].copy()

            result = {
                "symbol": symbol,
                "total_green_signals": len(green_signals),
                "batch_num": batch_num,
                "symbol_num": symbol_num
            }

            if len(green_signals) > 0:
                latest_signal = green_signals.iloc[-1]
                days_ago = (datetime.now(self.ist_tz) - latest_signal['datetime']).days

                # Get black line candle data
                signal_idx = latest_signal.name
                black_line_idx = signal_idx - self.black_line_offset

                black_line_data = df.loc[black_line_idx] if black_line_idx >= 0 else None

                result.update({
                    "has_signal": True,
                    "latest_signal_date": latest_signal['datetime'],
                    "latest_signal_price": latest_signal['close'],
                    "latest_signal_rsi": latest_signal['rsi'],
                    "latest_signal_volume": latest_signal['volume'],
                    "days_ago": days_ago,
                    "above_ema": latest_signal['close'] > latest_signal['ema'],
                    "rs_rating": latest_signal['rs_rating'],
                    "black_line_date": black_line_data['datetime'] if black_line_data is not None else None,
                    "black_line_price": black_line_data['close'] if black_line_data is not None else None,
                })

                if days_ago <= self.lookback_days:
                    self.green_line_signals.append(result)
                    self.safe_print(f"✅ {symbol}: GREEN LINE on {latest_signal['datetime'].strftime('%Y-%m-%d')} ({days_ago}d ago) | RS: {latest_signal['rs_rating']:.1f}")
                else:
                    self.safe_print(f"○ {symbol}: Old signal ({days_ago}d ago)")
            else:
                result["has_signal"] = False
                self.safe_print(f"○ {symbol}: No green line signals")

            return result

        except Exception as e:
            error_result = {"symbol": symbol, "error": str(e)}
            self.errors.append(error_result)
            self.safe_print(f"✗ Error: {symbol} - {str(e)}")
            return error_result

    def process_batch(self, batch_symbols: List[str], batch_num: int) -> List[Dict]:
        """Process batch of symbols"""
        results = []
        for i, symbol in enumerate(batch_symbols, 1):
            result = self.analyze_symbol(symbol, batch_num, i)
            results.append(result)
            time.sleep(0.5)  # Rate limiting
        return results

    def scan_multiple_symbols_batched(self, symbols: List[str]) -> List[Dict]:
        """Scan multiple symbols in batches"""
        self.all_results = []
        self.green_line_signals = []
        self.errors = []

        symbol_batches = [symbols[i:i + self.batch_size]
                         for i in range(0, len(symbols), self.batch_size)]

        self.safe_print(f"\n🚀 STARTING GREEN VERTICAL LINE SCAN")
        self.safe_print(f"{'=' * 70}")
        self.safe_print(f"Total symbols: {len(symbols)}")
        self.safe_print(f"Batch size: {self.batch_size}")
        self.safe_print(f"Timeframe: Daily, Last {self.lookback_days} days")
        self.safe_print(f"{'=' * 70}")

        start_time = time.time()
        results = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = []
            for batch_num, batch_symbols in enumerate(symbol_batches, 1):
                futures.append(executor.submit(self.process_batch, batch_symbols, batch_num))

            for future in as_completed(futures):
                batch_results = future.result()
                results.extend(batch_results)

        self.all_results = results
        self.green_line_signals = [r for r in results if r.get('has_signal') and r.get('days_ago', 999) <= self.lookback_days]

        duration = time.time() - start_time
        self.safe_print(f"\n🏁 SCAN COMPLETE!")
        self.safe_print(f"Duration: {duration:.2f}s ({duration/60:.1f}m)")

        return self.all_results

    def print_summary(self):
        """Print summary of green vertical line signals"""
        self.safe_print(f"\n{'=' * 70}")
        self.safe_print(f"GREEN VERTICAL LINE SCAN RESULTS")
        self.safe_print(f"{'=' * 70}")
        self.safe_print(f"Total scanned: {len(self.all_results)}")
        self.safe_print(f"Green line signals found: {len(self.green_line_signals)}")
        self.safe_print(f"Errors: {len(self.errors)}")

        if self.green_line_signals:
            sorted_signals = sorted(self.green_line_signals, key=lambda x: x['days_ago'])

            self.safe_print(f"\n✅ GREEN VERTICAL LINE SIGNALS:")
            self.safe_print(f"{'=' * 70}")
            for i, signal in enumerate(sorted_signals, 1):
                self.safe_print(f"\n{i}. {signal['symbol']}")
                self.safe_print(f"   Signal Date: {signal['latest_signal_date'].strftime('%Y-%m-%d')} ({signal['days_ago']}d ago)")
                self.safe_print(f"   Price: ₹{signal['latest_signal_price']:.2f}")
                self.safe_print(f"   RSI: {signal['latest_signal_rsi']:.2f}")
                self.safe_print(f"   RS Rating: {signal['rs_rating']:.1f}")
                self.safe_print(f"   Above EMA(50): {'✓' if signal['above_ema'] else '✗'}")
                if signal.get('black_line_date'):
                    self.safe_print(f"   Black Line Date: {signal['black_line_date'].strftime('%Y-%m-%d')}")
                    self.safe_print(f"   Black Line Price: ₹{signal['black_line_price']:.2f}")

# ============================================================
# MAIN EXECUTION
# ============================================================

def main():
    """Main execution"""

    # Fyers credentials
    app_id = "UCCKF6TZMH-100"
    secret_id = "ATCHIMPFHV"

    print("=" * 80)
    print("GREEN VERTICAL LINE SCANNER - FYERS API (DAILY TIMEFRAME)")
    print("=" * 80)

    # Authentication
    try:
        print("\n🔐 AUTHENTICATION")
        print("-" * 80)

        session = fyersModel.SessionModel(
            client_id=app_id,
            secret_key=secret_id,
            redirect_uri="https://www.google.com",
            response_type="code",
            grant_type="authorization_code"
        )

        auth_url = session.generate_authcode()
        print("Step 1: Visit this URL:")
        print(auth_url)
        print("-" * 80)
        auth_code = input("\nStep 2: Enter auth_code: ")

        session.set_token(auth_code)
        token_response = session.generate_token()
        access_token = token_response["access_token"]

        print("✅ Authentication successful!\n")

        fyers = fyersModel.FyersModel(
            client_id=app_id,
            token=access_token,
            is_async=False,
            log_path=""
        )

    except Exception as e:
        print(f"❌ Authentication failed: {str(e)}")
        return

    # Initialize scanner
    scanner = GreenVerticalLineScanner(fyers, batch_size=10, max_workers=3)

    # Load symbols
    print("=" * 80)
    print("LOAD SYMBOLS")
    print("=" * 80)

    try:
        symbols_df = pd.read_csv('/content/Short term.csv')
        symbols = symbols_df['Symbol'].tolist()
        print(f"✅ Loaded {len(symbols)} symbols from nsedata_modified.csv")
    except:
        print("⚠️  nsedata_modified.csv not found. Using sample symbols.")
        symbols = ['GRANULES', 'CINELINE', 'RELIANCE', 'TCS', 'INFY',
                  'HDFCBANK', 'ICICIBANK', 'WIPRO', 'AXISBANK', 'LT']

    # Ask how many to scan
    num = input(f"\nHow many symbols to scan? (Enter for all {len(symbols)}): ").strip()
    if num:
        try:
            symbols = symbols[:int(num)]
        except:
            pass

    print(f"\n🚀 Starting scan of {len(symbols)} symbols...")

    # Scan
    results = scanner.scan_multiple_symbols_batched(symbols)

    # Summary
    scanner.print_summary()

    # Save results
    if scanner.green_line_signals:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        signals_df = pd.DataFrame(scanner.green_line_signals)
        signals_file = f'green_vertical_line_signals_{timestamp}.csv'
        signals_df.to_csv(signals_file, index=False)
        print(f"\n📁 Green line signals saved: {signals_file}")

        # Download
        try:
            from google.colab import files
            files.download(signals_file)
            print(f"✅ Downloaded: {signals_file}")
        except:
            print("⚠️  Manual download required")

    print("\n" + "=" * 80)
    print("SCAN COMPLETE! ✅")
    print("=" * 80)

# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":
    main()
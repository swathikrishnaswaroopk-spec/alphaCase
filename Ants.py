"""
=================================================================================
ANTS + MOMENTUM HISTOGRAM SCANNER - Daily Timeframe
=================================================================================
Converts TradingView Pine Script to Python
Detects:
1. ANTS signals (Full, Partial levels)
2. Momentum Histogram (Bright Green, Light Green, Red)
3. Histogram Green Section Detection
4. Bright Histogram First Detection
5. 21 EMA confirmation
=================================================================================
"""

from fyers_apiv3 import fyersModel
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import pytz
import time
from typing import Optional, Dict, List, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

# ============================================================
# ANTS + MOMENTUM HISTOGRAM SCANNER CLASS
# ============================================================

class AntsHistogramScanner:
    def __init__(self, fyers_client, batch_size: int = 10, max_workers: int = 3):
        self.fyers = fyers_client
        self.batch_size = batch_size
        self.max_workers = max_workers
        self.print_lock = Lock()

        # Timeframe
        self.resolution = "D"  # Daily
        self.lookback_days = 90

        # ========== ANTS PARAMETERS ==========
        self.lookback = 15  # Lookback Period
        self.min_up_days = 12  # Min Up Days (12 out of 15)
        self.price_pct = 0.20  # Min Price % Gain (20%)
        self.vol_pct = 0.20  # Min Volume % Increase (20%)
        self.vol_long_term = 50  # Long-term Volume SMA Period
        self.show_only_full = False  # Show only full green ANTS

        # ========== HISTOGRAM PARAMETERS ==========
        self.fast_length = 12  # Fast MA length
        self.slow_length = 26  # Slow MA length
        self.atr_avg_length = 12  # ATR Average length
        self.signal_length = 9  # Signal line smoothing
        self.length_sell = 10  # ATR length
        self.smoothing = "RMA"  # Oscillator smoothing method

        # ========== EMA PARAMETERS ==========
        self.ema21_period = 21  # 21 EMA

        # ANTS Signal Levels
        self.ANTS_NONE = 0
        self.ANTS_MOM = 1
        self.ANTS_MOM_VOL = 2
        self.ANTS_MOM_PR = 3
        self.ANTS_FULL = 4

        self.ist_tz = pytz.timezone('Asia/Kolkata')
        self.all_results = []
        self.signal_results = []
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

            return df.reset_index(drop=True)

        except Exception as e:
            return None

    # ========== ANTS CALCULATIONS ==========

    def calculate_ants_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate ANTS signals"""
        # Up day detection
        df['up_day'] = df['close'] > df['close'].shift(1)

        # Count up days in lookback period
        df['up_count'] = df['up_day'].rolling(window=self.lookback).sum()
        df['momentum_ok'] = df['up_count'] >= self.min_up_days

        # Price gain calculation
        df['price_start'] = df['close'].shift(self.lookback - 1)
        df['price_gain'] = (df['close'] - df['price_start']) / df['price_start']
        df['price_ok'] = df['price_gain'] >= self.price_pct

        # Volume calculation
        df['vol_short'] = df['volume'].rolling(window=self.lookback).mean()
        df['vol_long'] = df['volume'].rolling(window=self.vol_long_term).mean()
        df['vol_ok'] = df['vol_short'] >= df['vol_long'] * (1 + self.vol_pct)

        # ANTS Level determination
        df['ants_level'] = self.ANTS_NONE

        for i in range(len(df)):
            # Handle NaN values
            if pd.isna(df.loc[i, 'momentum_ok']):
                df.loc[i, 'ants_level'] = self.ANTS_NONE
                continue

            if df.loc[i, 'momentum_ok']:
                price_ok = df.loc[i, 'price_ok'] if not pd.isna(df.loc[i, 'price_ok']) else False
                vol_ok = df.loc[i, 'vol_ok'] if not pd.isna(df.loc[i, 'vol_ok']) else False

                if price_ok and vol_ok:
                    df.loc[i, 'ants_level'] = self.ANTS_FULL
                elif price_ok:
                    df.loc[i, 'ants_level'] = self.ANTS_MOM_PR
                elif vol_ok:
                    df.loc[i, 'ants_level'] = self.ANTS_MOM_VOL
                else:
                    df.loc[i, 'ants_level'] = self.ANTS_MOM

        # New green ANTS detection
        df['new_green_ants'] = (df['ants_level'] == self.ANTS_FULL) & (df['ants_level'].shift(1) != self.ANTS_FULL)

        return df

    # ========== HISTOGRAM CALCULATIONS ==========

    def ma_function(self, data: pd.Series, length: int, method: str = "RMA") -> pd.Series:
        """Moving average function"""
        if method == "RMA":
            return data.ewm(span=length, adjust=False).mean()  # RMA approximation
        elif method == "SMA":
            return data.rolling(window=length).mean()
        elif method == "EMA":
            return data.ewm(span=length, adjust=False).mean()
        elif method == "WMA":
            weights = np.arange(1, length + 1)
            return data.rolling(window=length).apply(lambda x: (x * weights).sum() / weights.sum(), raw=False)
        else:
            return data.ewm(span=length, adjust=False).mean()

    def calculate_histogram(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate Momentum Histogram"""
        # MACD calculation
        fast_ma = df['close'].ewm(span=self.fast_length, adjust=False).mean()
        slow_ma = df['close'].ewm(span=self.slow_length, adjust=False).mean()
        df['macd'] = fast_ma - slow_ma

        # Signal line
        df['signal'] = df['macd'].ewm(span=self.signal_length, adjust=False).mean()

        # ATR True Range
        tr1 = df['high'] - df['low']
        tr2 = abs(df['high'] - df['close'].shift(1))
        tr3 = abs(df['low'] - df['close'].shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

        # ATR with scaling
        atrn_sell = self.ma_function(tr * 1.25, self.length_sell, self.smoothing)
        atr_avg_sell = atrn_sell.ewm(span=self.atr_avg_length, adjust=False).mean()

        # Histogram calculation
        df['hist'] = df['signal'] - (atr_avg_sell - df['signal'])

        # Histogram colors/states
        df['histogram_green'] = df['hist'] > 0
        df['histogram_bright_green'] = df['histogram_green'] & (df['hist'] > df['hist'].shift(1))
        df['histogram_light_green'] = df['histogram_green'] & (df['hist'] <= df['hist'].shift(1))

        # First bright histogram detection (fixed: use NOT operator on boolean, not float)
        df['first_bright_histogram'] = df['histogram_bright_green'] & (~df['histogram_bright_green'].shift(1).fillna(False))

        # First green section (after red)
        df['histogram_was_red'] = df['hist'].shift(1) <= 0
        df['first_green_section'] = df['histogram_green'] & df['histogram_was_red'].fillna(False)

        return df

    # ========== EMA CALCULATIONS ==========

    def calculate_ema21(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate 21 EMA"""
        df['ema21'] = df['close'].ewm(span=self.ema21_period, adjust=False).mean()
        return df

    # ========== COMBINED SIGNAL DETECTION ==========

    def detect_combined_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Detect combined ANTS + Histogram signals"""
        # Full ANTS with histogram
        df['full_ants_with_histogram'] = (df['ants_level'] == self.ANTS_FULL) & df['histogram_green']

        # Full ANTS with bright histogram (HIGH CONVICTION)
        df['green_ants_bright_histogram'] = (df['ants_level'] == self.ANTS_FULL) & df['histogram_bright_green']

        # Full ANTS with light histogram (CAUTION)
        df['green_ants_light_histogram'] = (df['ants_level'] == self.ANTS_FULL) & df['histogram_light_green']

        # Partial ANTS with histogram
        df['partial_ants_with_histogram'] = ((df['ants_level'] > self.ANTS_MOM) &
                                            (df['ants_level'] < self.ANTS_FULL) &
                                            df['histogram_green'])

        # New signal detections (fixed: handle NaN/boolean properly)
        prev_ants_full = df['ants_level'].shift(1) == self.ANTS_FULL
        prev_bright = df['histogram_bright_green'].shift(1).fillna(False)

        df['new_green_ants_bright_hist'] = (df['green_ants_bright_histogram'] &
                                           ~(prev_ants_full & prev_bright))

        df['new_green_ants_any_hist'] = (df['full_ants_with_histogram'] &
                                        (df['ants_level'].shift(1) != self.ANTS_FULL))

        return df

    # ========== SIGNAL STRENGTH SCORING ==========

    def calculate_signal_strength(self, row) -> str:
        """Calculate signal strength/conviction level"""
        if row['green_ants_bright_histogram']:
            return "🟢 MVP - BRIGHT (Highest Conviction)"
        elif row['green_ants_light_histogram']:
            return "🟡 MVP - LIGHT (Caution)"
        elif row['full_ants_with_histogram']:
            return "🟢 FULL ANTS + Histogram"
        elif row['ants_level'] == self.ANTS_FULL:
            return "🟢 FULL ANTS (No Histogram)"
        elif row['partial_ants_with_histogram']:
            return "🔵 PARTIAL ANTS + Histogram"
        elif row['ants_level'] > self.ANTS_NONE:
            return "⚪ Partial ANTS Only"
        else:
            return "No Signal"

    def analyze_symbol(self, symbol: str, batch_num: int = 0, symbol_num: int = 0) -> Dict:
        """Analyze single symbol for ANTS + Histogram signals"""
        try:
            df = self.get_historical_data(symbol, days_back=self.lookback_days)

            if df is None or len(df) < 60:
                error_result = {"symbol": symbol, "error": "Insufficient data"}
                self.errors.append(error_result)
                return error_result

            # Calculate all indicators
            df = self.calculate_ants_signals(df)
            df = self.calculate_histogram(df)
            df = self.calculate_ema21(df)
            df = self.detect_combined_signals(df)

            # Find latest signal
            latest_row = df.iloc[-1]
            result = {
                "symbol": symbol,
                "batch_num": batch_num,
                "symbol_num": symbol_num
            }

            # Check for any active signal
            has_any_signal = (latest_row['ants_level'] > self.ANTS_NONE or
                            latest_row['histogram_green'])

            result["has_signal"] = has_any_signal
            result["signal_type"] = self.calculate_signal_strength(latest_row)

            if has_any_signal:
                # ANTS Details
                result["ants_level"] = int(latest_row['ants_level'])
                result["ants_level_name"] = self._get_ants_level_name(latest_row['ants_level'])
                result["momentum_ok"] = bool(latest_row['momentum_ok'])
                result["price_ok"] = bool(latest_row['price_ok'])
                result["volume_ok"] = bool(latest_row['vol_ok'])
                result["price_gain_pct"] = float(latest_row['price_gain'] * 100)

                # Histogram Details
                result["histogram_value"] = float(latest_row['hist'])
                result["histogram_green"] = bool(latest_row['histogram_green'])
                result["histogram_bright_green"] = bool(latest_row['histogram_bright_green'])
                result["histogram_light_green"] = bool(latest_row['histogram_light_green'])
                result["first_bright_histogram"] = bool(latest_row['first_bright_histogram'])
                result["first_green_section"] = bool(latest_row['first_green_section'])

                # Price & EMA
                result["current_price"] = float(latest_row['close'])
                result["ema21"] = float(latest_row['ema21'])
                result["above_ema21"] = bool(latest_row['close'] > latest_row['ema21'])

                # Date
                result["signal_date"] = latest_row['datetime']
                days_ago = (datetime.now(self.ist_tz) - latest_row['datetime']).days
                result["days_ago"] = days_ago

                # Find when signal started (look back for new signal detection)
                for i in range(len(df) - 1, -1, -1):
                    if df.loc[i, 'new_green_ants'] or df.loc[i, 'new_green_ants_bright_hist']:
                        result["signal_start_date"] = df.loc[i, 'datetime']
                        result["signal_duration_days"] = (latest_row['datetime'] - df.loc[i, 'datetime']).days
                        break

                # Print summary
                if result["signal_type"] != "No Signal":
                    self.safe_print(f"✅ {symbol}: {result['signal_type']} | Price: ₹{result['current_price']:.2f} | Hist: {result['histogram_value']:.3f}")
                    self.signal_results.append(result)
                else:
                    self.safe_print(f"○ {symbol}: No active signals")
            else:
                self.safe_print(f"○ {symbol}: No signals detected")

            return result

        except Exception as e:
            error_result = {"symbol": symbol, "error": str(e)}
            self.errors.append(error_result)
            self.safe_print(f"✗ Error: {symbol} - {str(e)}")
            return error_result

    def _get_ants_level_name(self, level: int) -> str:
        """Get ANTS level name"""
        if level == self.ANTS_FULL:
            return "FULL (Mom + Price + Vol)"
        elif level == self.ANTS_MOM_PR:
            return "Momentum + Price"
        elif level == self.ANTS_MOM_VOL:
            return "Momentum + Volume"
        elif level == self.ANTS_MOM:
            return "Momentum Only"
        else:
            return "None"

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
        self.signal_results = []
        self.errors = []

        symbol_batches = [symbols[i:i + self.batch_size]
                         for i in range(0, len(symbols), self.batch_size)]

        self.safe_print(f"\n🚀 ANTS + MOMENTUM HISTOGRAM SCAN (DAILY)")
        self.safe_print(f"{'=' * 80}")
        self.safe_print(f"Total symbols: {len(symbols)}")
        self.safe_print(f"Batch size: {self.batch_size}")
        self.safe_print(f"Timeframe: Daily, Last {self.lookback_days} days")
        self.safe_print(f"ANTS Settings: {self.lookback} lookback, {self.min_up_days} min up days, {self.price_pct*100:.0f}% price gain")
        self.safe_print(f"{'=' * 80}")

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
        duration = time.time() - start_time

        self.safe_print(f"\n🏁 SCAN COMPLETE!")
        self.safe_print(f"Duration: {duration:.2f}s ({duration/60:.1f}m)")

        return self.all_results

    def print_summary(self):
        """Print summary of signals"""
        self.safe_print(f"\n{'=' * 80}")
        self.safe_print(f"ANTS + MOMENTUM HISTOGRAM SCAN RESULTS")
        self.safe_print(f"{'=' * 80}")
        self.safe_print(f"Total scanned: {len(self.all_results)}")
        self.safe_print(f"Signals found: {len(self.signal_results)}")
        self.safe_print(f"Errors: {len(self.errors)}")

        if self.signal_results:
            # Sort by conviction
            conviction_order = {
                "🟢 MVP - BRIGHT (Highest Conviction)": 0,
                "🟢 MVP - LIGHT (Caution)": 1,
                "🟢 FULL ANTS + Histogram": 2,
                "🟢 FULL ANTS (No Histogram)": 3,
                "🔵 PARTIAL ANTS + Histogram": 4,
                "⚪ Partial ANTS Only": 5
            }
            sorted_signals = sorted(self.signal_results,
                                  key=lambda x: (conviction_order.get(x['signal_type'], 999), x.get('days_ago', 999)))

            self.safe_print(f"\n✅ ACTIVE SIGNALS (Sorted by Conviction):")
            self.safe_print(f"{'=' * 80}")
            for i, signal in enumerate(sorted_signals, 1):
                self.safe_print(f"\n{i}. {signal['symbol']} - {signal['signal_type']}")
                self.safe_print(f"   Date: {signal['signal_date'].strftime('%Y-%m-%d')} ({signal['days_ago']}d ago)")
                self.safe_print(f"   Price: ₹{signal['current_price']:.2f} | EMA21: ₹{signal['ema21']:.2f}")
                self.safe_print(f"   ANTS Level: {signal['ants_level_name']}")
                self.safe_print(f"   Histogram Value: {signal['histogram_value']:.4f}")
                if signal['histogram_bright_green']:
                    self.safe_print(f"   📈 Histogram: BRIGHT GREEN (Accelerating)")
                elif signal['histogram_light_green']:
                    self.safe_print(f"   📉 Histogram: LIGHT GREEN (Decelerating)")
                self.safe_print(f"   First Green Section: {'✓' if signal['first_green_section'] else '✗'}")
                if 'signal_duration_days' in signal:
                    self.safe_print(f"   Duration: {signal['signal_duration_days']} days")

# ============================================================
# MAIN EXECUTION
# ============================================================

def main():
    """Main execution"""

    # Fyers credentials
    app_id = "UCCKF6TZMH-100"
    secret_id = "ATCHIMPFHV"

    print("=" * 80)
    print("ANTS + MOMENTUM HISTOGRAM SCANNER - FYERS API (DAILY TIMEFRAME)")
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
    scanner = AntsHistogramScanner(fyers, batch_size=10, max_workers=3)

    # Load symbols
    print("=" * 80)
    print("LOAD SYMBOLS")
    print("=" * 80)

    try:
        symbols_df = pd.read_csv('/content/mydata.csv')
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
    if scanner.signal_results:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        signals_df = pd.DataFrame(scanner.signal_results)
        signals_file = f'ants_histogram_signals_{timestamp}.csv'
        signals_df.to_csv(signals_file, index=False)
        print(f"\n📁 Signals saved: {signals_file}")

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
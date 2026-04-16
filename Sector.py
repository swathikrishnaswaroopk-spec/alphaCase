
"""
=================================================================================
NSE MTF SECTOR ROTATION DASHBOARD v3.0 — Multi-Timeframe RRG
=================================================================================
Concept  : Weekly RRG sets macro bias + Daily RRG gives swing entry timing
           Only when BOTH timeframes agree → High-conviction trade signal

Architecture:
  Panel 1 → Weekly RRG   (8w tail, RS=14, Mom=5)  — macro bias
  Panel 2 → Daily RRG    (8d tail, RS=10, Mom=3)  — swing timing
  Panel 3 → MTF Matrix   (combined score 0-10)     — confirmation table

MTF Scoring:
  Weekly=Leading  + Daily=Leading   → Score 10 — CONFIRMED LEADER   ✅
  Weekly=Leading  + Daily=Improving → Score 8  — EARLY ENTRY SETUP  🔄
  Weekly=Improving+ Daily=Leading   → Score 6  — SHORT BURST        ⚡
  Weekly=Improving+ Daily=Improving → Score 5  — RECOVERY BUILDING  👁
  All others                        → Score ≤3 — AVOID              ❌

TWO-TIER PRIME BTST (AlphaEdge proprietary):
  ─────────────────────────────────────────────────────────────────────
  TIER 1 — SECTOR PRIME:
    Fires on FIRST DAY a sector/theme crosses into 10/10.
    Rules:
      1. Today score == 10  (Leading Weekly + Leading Daily)
      2. Yesterday score  < 10  (crossover day)
      3. Day of week ≠ Friday  (weekend gap trap blocked)
      4. Cooldown: no repeat Prime same sector within 5 days

  TIER 2 — STOCK PRIME (within fired Prime sector):
    Runs on the curated 10-stock pool attached to every sector/theme.
    Filters:
      • Daily RS-Ratio vs NIFTY > 100
      • Avg daily turnover > ₹20 Cr
      • Price not within 3% of 52w high  (extension filter)
      • Price > ₹50
    Top-2 survivors by RS score = actionable BTST candidates

CHANGES IN v3:
  • Key Indices layer removed from RRG plotting entirely
  • VIX = silent background suppressor only (no chart presence)
  • Market Regime Banner added (Midcap150, Smallcap250, Nifty500 quadrants)
  • Every NIFTY sectoral index now has 10 curated stocks for Tier-2 ranking
  • Overlap detector: flags stocks appearing in multiple fired Prime themes
  • Sector stock pools: 4 large-cap anchors + 4 mid-caps + 2 high-beta names
  • Dashboard mode: Sectoral | Thematic | All (no index breadth clutter)

Author: AlphaEdge — Built for swing trading NSE sector rotation
=================================================================================
"""

from fyers_apiv3 import fyersModel
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import pytz
import time
import os
import pickle
from typing import Dict, Tuple, Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict

# ═══════════════════════════════════════════════════════════════
# CREDENTIALS
# ═══════════════════════════════════════════════════════════════
APP_ID    = "UCCKF6TZMH-100"
SECRET_ID = "ATCHIMPFHV"
REDIRECT  = "https://www.google.com"

CACHE_DIR       = "rrg_cache"
CACHE_TTL_HOURS = 6


# ═══════════════════════════════════════════════════════════════
# FYERS AUTH
# ═══════════════════════════════════════════════════════════════
def authenticate() -> fyersModel.FyersModel:
    print("=" * 70)
    print("  NSE MTF SECTOR ROTATION DASHBOARD  v3.0")
    print("  Two-Tier Prime BTST  |  Sectoral + Thematic  |  AlphaEdge")
    print("=" * 70)
    print("\n🔐 FYERS AUTHENTICATION")
    print("-" * 70)

    session = fyersModel.SessionModel(
        client_id=APP_ID,
        secret_key=SECRET_ID,
        redirect_uri=REDIRECT,
        response_type="code",
        grant_type="authorization_code"
    )

    auth_url = session.generate_authcode()
    print("\nStep 1 → Open this URL in browser:")
    print(f"\n  {auth_url}\n")
    print("-" * 70)
    auth_code = input("Step 2 → Paste auth_code here: ").strip()

    session.set_token(auth_code)
    token_response = session.generate_token()
    access_token   = token_response["access_token"]

    fyers = fyersModel.FyersModel(
        client_id=APP_ID,
        token=access_token,
        is_async=False,
        log_path=""
    )
    print("\n✅ Authentication successful!\n")
    return fyers


# ═══════════════════════════════════════════════════════════════
# MTF RRG ENGINE  v3.0
# ═══════════════════════════════════════════════════════════════
class MTFRRGDashboard:

    BENCHMARK = "NSE:NIFTY50-INDEX"

    # ── Breadth symbols — silent background only, never plotted ─
    BREADTH_SYMBOLS = {
        "Midcap 150":   "NSE:NIFTYMIDCAP150-INDEX",
        "Smallcap 250": "NSE:NIFTYSMALLCAP250-INDEX",
        "Nifty 500":    "NSE:NIFTY500-INDEX",
    }
    VIX_SYMBOL = "NSE:INDIAVIX-INDEX"
    VIX_SUPPRESS_RSR = 102.0

    # ── Official NIFTY Sectoral Indices ──────────────────────────
    SECTORS = {
        "IT":           "NSE:NIFTYIT-INDEX",
        "Bank":         "NSE:NIFTYBANK-INDEX",
        "Pharma":       "NSE:NIFTYPHARMA-INDEX",
        "Auto":         "NSE:NIFTYAUTO-INDEX",
        "FMCG":         "NSE:NIFTYFMCG-INDEX",
        "Metal":        "NSE:NIFTYMETAL-INDEX",
        "Realty":       "NSE:NIFTYREALTY-INDEX",
        "PSU Bank":     "NSE:NIFTYPSUBANK-INDEX",
        "Media":        "NSE:NIFTYMEDIA-INDEX",
        "Energy":       "NSE:NIFTYENERGY-INDEX",
        "Infra":        "NSE:NIFTYINFRA-INDEX",
        "Pvt Bank":     "NSE:NIFTYPVTBANK-INDEX",
        "Healthcare":   "NSE:NIFTYHEALTHCARE-INDEX",
        "Commodities":  "NSE:NIFTYCOMMODITIES-INDEX",
        "Fin Services": "NSE:NIFTYFINSERV-INDEX",
        "Cons Durable": "NSE:NIFTYCONSUMERDURABLES-INDEX",
        "Oil & Gas":    "NSE:NIFTYOILGAS-INDEX",
        "Defence":      "NSE:NIFTYINDIADEFENCE-INDEX",
        "MidSmall IT":  "NSE:NIFTYMIDSMALLIT-INDEX",
        "MidSmall HC":  "NSE:NIFTYMIDSMALLHEALTHCARE-INDEX",
        "Consumption":  "NSE:NIFTYCONSUMPTION-INDEX",
        "MNC":          "NSE:NIFTYMNCIND-INDEX",
        "Digital":      "NSE:NIFTYINDIADIGITAL-INDEX",
    }

    # ═══════════════════════════════════════════════════════════
    # SECTORAL STOCK POOLS
    # 10 stocks per sector for Tier-2 BTST ranking
    # Layout: 4 large-cap anchors | 4 quality mid-caps | 2 high-beta
    # ═══════════════════════════════════════════════════════════
    SECTOR_STOCKS = {

        # ── IT ──────────────────────────────────────────────────
        # Anchors: TCS, Infy, Wipro, HCL
        # Mid-caps: Mphasis, Coforge, Persistent, LTIMindtree
        # High-beta: Tanla, Birlasoft
        "IT": [
            "NSE:TCS-EQ",
            "NSE:INFY-EQ",
            "NSE:WIPRO-EQ",
            "NSE:HCLTECH-EQ",
            "NSE:MPHASIS-EQ",
            "NSE:COFORGE-EQ",
            "NSE:PERSISTENT-EQ",
            "NSE:LTTS-EQ",
            "NSE:TANLA-EQ",
            "NSE:BSOFT-EQ",
        ],

        # ── Bank ────────────────────────────────────────────────
        # Note: HDFC Bank ~30% weight = tracks index, weak RS signal
        # Anchors: ICICI, Axis, Kotak, SBI
        # Mid-caps: Federal, IndusInd, IDFC First, Bandhan
        # High-beta: RBL, YES Bank
        "Bank": [
            "NSE:ICICIBANK-EQ",
            "NSE:AXISBANK-EQ",
            "NSE:KOTAKBANK-EQ",
            "NSE:SBIN-EQ",
            "NSE:FEDERALBNK-EQ",
            "NSE:INDUSINDBK-EQ",
            "NSE:IDFCFIRSTB-EQ",
            "NSE:BANDHANBNK-EQ",
            "NSE:RBLBANK-EQ",
            "NSE:YESBANK-EQ",
        ],

        # ── Pharma ──────────────────────────────────────────────
        # Anchors: Sun, Dr Reddy's, Cipla, Divi's
        # Mid-caps: Torrent, Alkem, Ipca, Lupin
        # High-beta: Laurus, Gland
        "Pharma": [
            "NSE:SUNPHARMA-EQ",
            "NSE:DRREDDY-EQ",
            "NSE:CIPLA-EQ",
            "NSE:DIVISLAB-EQ",
            "NSE:TORNTPHARM-EQ",
            "NSE:ALKEM-EQ",
            "NSE:IPCALAB-EQ",
            "NSE:LUPIN-EQ",
            "NSE:LAURUSLABS-EQ",
            "NSE:GLAND-EQ",
        ],

        # ── Auto ────────────────────────────────────────────────
        # Anchors: M&M, Maruti, Tata Motors, Bajaj Auto
        # Mid-caps: Hero MotoCorp, TVS Motor, Eicher, Ashok Leyland
        # High-beta: Motherson, Sona BLW
        "Auto": [
            "NSE:MM-EQ",
            "NSE:MARUTI-EQ",
            "NSE:TATAMOTORS-EQ",
            "NSE:BAJAJ-AUTO-EQ",
            "NSE:HEROMOTOCO-EQ",
            "NSE:TVSMOTOR-EQ",
            "NSE:EICHERMOT-EQ",
            "NSE:ASHOKLEY-EQ",
            "NSE:MOTHERSON-EQ",
            "NSE:SONACOMS-EQ",
        ],

        # ── FMCG ────────────────────────────────────────────────
        # Anchors: HUL, ITC, Nestle, Britannia
        # Mid-caps: Dabur, Marico, Emami, Colgate
        # High-beta: Tata Consumer, Zydus Wellness
        "FMCG": [
            "NSE:HINDUNILVR-EQ",
            "NSE:ITC-EQ",
            "NSE:NESTLEIND-EQ",
            "NSE:BRITANNIA-EQ",
            "NSE:DABUR-EQ",
            "NSE:MARICO-EQ",
            "NSE:EMAMILTD-EQ",
            "NSE:COLPAL-EQ",
            "NSE:TATACONSUM-EQ",
            "NSE:ZYDUSWELL-EQ",
        ],

        # ── Metal ────────────────────────────────────────────────
        # Anchors: Tata Steel, Hindalco, JSW Steel, SAIL
        # Mid-caps: NMDC, Vedanta, Jindal Steel, APL Apollo
        # High-beta: NALCO, Ratnamani
        "Metal": [
            "NSE:TATASTEEL-EQ",
            "NSE:HINDALCO-EQ",
            "NSE:JSWSTEEL-EQ",
            "NSE:SAIL-EQ",
            "NSE:NMDC-EQ",
            "NSE:VEDL-EQ",
            "NSE:JINDALSTEL-EQ",
            "NSE:APLAPOLLO-EQ",
            "NSE:NATIONALUM-EQ",
            "NSE:RATNAMANI-EQ",
        ],

        # ── Realty ──────────────────────────────────────────────
        # Anchors: DLF, Lodha, Godrej Properties, Prestige
        # Mid-caps: Sobha, Brigade, Oberoi, Phoenix
        # High-beta: Signature Global, Sunteck
        "Realty": [
            "NSE:DLF-EQ",
            "NSE:LODHA-EQ",
            "NSE:GODREJPROP-EQ",
            "NSE:PRESTIGE-EQ",
            "NSE:SOBHA-EQ",
            "NSE:BRIGADE-EQ",
            "NSE:OBEROIRLTY-EQ",
            "NSE:PHOENIXLTD-EQ",
            "NSE:SIGNATURE-EQ",
            "NSE:SUNTECK-EQ",
        ],

        # ── PSU Bank ─────────────────────────────────────────────
        # Anchors: SBI, Bank of Baroda, PNB, Canara
        # Mid-caps: Union Bank, Indian Bank, Bank of India, UCO
        # High-beta: Central Bank, IOB
        "PSU Bank": [
            "NSE:SBIN-EQ",
            "NSE:BANKBARODA-EQ",
            "NSE:PNB-EQ",
            "NSE:CANBK-EQ",
            "NSE:UNIONBANK-EQ",
            "NSE:INDIANB-EQ",
            "NSE:BANKINDIA-EQ",
            "NSE:UCOBANK-EQ",
            "NSE:CENTRALBK-EQ",
            "NSE:IOB-EQ",
        ],

        # ── Media ────────────────────────────────────────────────
        # Thin sector — 6 liquid names only, padded to 8
        # Anchors: Zee, Sun TV, PVR Inox, Network18
        # Mid-caps: TV Today, Hathway, Den Networks, Tips Music
        "Media": [
            "NSE:ZEEL-EQ",
            "NSE:SUNTV-EQ",
            "NSE:PVRINOX-EQ",
            "NSE:NETWORK18-EQ",
            "NSE:TVTODAY-EQ",
            "NSE:HATHWAY-EQ",
            "NSE:DEN-EQ",
            "NSE:TIPSINDLTD-EQ",
        ],

        # ── Energy ───────────────────────────────────────────────
        # Anchors: ONGC, NTPC, Power Grid, Coal India
        # Mid-caps: NHPC, SJVN, Torrent Power, CESC
        # High-beta: IREDA, REC
        "Energy": [
            "NSE:ONGC-EQ",
            "NSE:NTPC-EQ",
            "NSE:POWERGRID-EQ",
            "NSE:COALINDIA-EQ",
            "NSE:NHPC-EQ",
            "NSE:SJVN-EQ",
            "NSE:TORNTPOWER-EQ",
            "NSE:CESC-EQ",
            "NSE:IREDA-EQ",
            "NSE:RECLTD-EQ",
        ],

        # ── Infra ─────────────────────────────────────────────────
        # Anchors: L&T, Adani Ports, Ultratech, ABB
        # Mid-caps: Siemens, KEC, Kalpataru, NCC
        # High-beta: IRB Infra, PNC Infratech
        "Infra": [
            "NSE:LT-EQ",
            "NSE:ADANIPORTS-EQ",
            "NSE:ULTRACEMCO-EQ",
            "NSE:ABB-EQ",
            "NSE:SIEMENS-EQ",
            "NSE:KECL-EQ",
            "NSE:KPIL-EQ",
            "NSE:NCC-EQ",
            "NSE:IRB-EQ",
            "NSE:PNCINFRA-EQ",
        ],

        # ── Pvt Bank ─────────────────────────────────────────────
        # Anchors: HDFC Bank, ICICI, Kotak, Axis
        # Mid-caps: IndusInd, Federal, IDFC First, Bandhan
        # High-beta: RBL, City Union
        "Pvt Bank": [
            "NSE:HDFCBANK-EQ",
            "NSE:ICICIBANK-EQ",
            "NSE:KOTAKBANK-EQ",
            "NSE:AXISBANK-EQ",
            "NSE:INDUSINDBK-EQ",
            "NSE:FEDERALBNK-EQ",
            "NSE:IDFCFIRSTB-EQ",
            "NSE:BANDHANBNK-EQ",
            "NSE:RBLBANK-EQ",
            "NSE:CUB-EQ",
        ],

        # ── Healthcare ───────────────────────────────────────────
        # Anchors: Apollo, Max, Sun Pharma, Cipla
        # Mid-caps: Fortis, Narayana, Metropolis, Dr Lal
        # High-beta: Rainbow, Krsnaa
        "Healthcare": [
            "NSE:APOLLOHOSP-EQ",
            "NSE:MAXHEALTH-EQ",
            "NSE:SUNPHARMA-EQ",
            "NSE:CIPLA-EQ",
            "NSE:FORTIS-EQ",
            "NSE:NARAYANHA-EQ",
            "NSE:METROPOLIS-EQ",
            "NSE:LALPATHLAB-EQ",
            "NSE:RAINBOW-EQ",
            "NSE:KRSNAA-EQ",
        ],

        # ── Commodities ──────────────────────────────────────────
        # Anchors: Tata Steel, Hindalco, ONGC, Coal India
        # Mid-caps: NMDC, Vedanta, JSW Steel, SAIL
        # High-beta: NALCO, Deepak Nitrite
        "Commodities": [
            "NSE:TATASTEEL-EQ",
            "NSE:HINDALCO-EQ",
            "NSE:ONGC-EQ",
            "NSE:COALINDIA-EQ",
            "NSE:NMDC-EQ",
            "NSE:VEDL-EQ",
            "NSE:JSWSTEEL-EQ",
            "NSE:SAIL-EQ",
            "NSE:NATIONALUM-EQ",
            "NSE:DEEPAKNTR-EQ",
        ],

        # ── Fin Services ─────────────────────────────────────────
        # Anchors: HDFC Bank, Bajaj Finance, Chola, Shriram
        # Mid-caps: Muthoot, Manappuram, L&T Finance, PFC
        # High-beta: IIFL Finance, Five-Star
        "Fin Services": [
            "NSE:HDFCBANK-EQ",
            "NSE:BAJFINANCE-EQ",
            "NSE:CHOLAFIN-EQ",
            "NSE:SHRIRAMFIN-EQ",
            "NSE:MUTHOOTFIN-EQ",
            "NSE:MANAPPURAM-EQ",
            "NSE:L&TFH-EQ",
            "NSE:PFC-EQ",
            "NSE:IIFL-EQ",
            "NSE:FIVESTAR-EQ",
        ],

        # ── Cons Durable ─────────────────────────────────────────
        # Anchors: Titan, Havells, Voltas, Whirlpool
        # Mid-caps: Blue Star, Crompton, Dixon, Amber
        # High-beta: Kaynes, Ideaforge
        "Cons Durable": [
            "NSE:TITAN-EQ",
            "NSE:HAVELLS-EQ",
            "NSE:VOLTAS-EQ",
            "NSE:WHIRLPOOL-EQ",
            "NSE:BLUESTAR-EQ",
            "NSE:CROMPTON-EQ",
            "NSE:DIXON-EQ",
            "NSE:AMBER-EQ",
            "NSE:KAYNES-EQ",
            "NSE:VGUARD-EQ",
        ],

        # ── Oil & Gas ─────────────────────────────────────────────
        # Anchors: Reliance, ONGC, IOC, BPCL
        # Mid-caps: HPCL, GAIL, Gujarat Gas, Petronet
        # High-beta: IGL, MGL
        "Oil & Gas": [
            "NSE:RELIANCE-EQ",
            "NSE:ONGC-EQ",
            "NSE:IOC-EQ",
            "NSE:BPCL-EQ",
            "NSE:HINDPETRO-EQ",
            "NSE:GAIL-EQ",
            "NSE:GUJARATGAS-EQ",
            "NSE:PETRONET-EQ",
            "NSE:IGL-EQ",
            "NSE:MGL-EQ",
        ],

        # ── Defence ──────────────────────────────────────────────
        # Anchors: HAL, BEL, Mazagon Dock, Cochin Shipyard
        # Mid-caps: GRSE, BEML, Data Patterns, MTAR
        # High-beta: Paras Defence, ideaForge
        "Defence": [
            "NSE:HAL-EQ",
            "NSE:BEL-EQ",
            "NSE:MAZDOCK-EQ",
            "NSE:COCHINSHIP-EQ",
            "NSE:GRSE-EQ",
            "NSE:BEML-EQ",
            "NSE:DATAPATTNS-EQ",
            "NSE:MTAR-EQ",
            "NSE:PARAS-EQ",
            "NSE:IDEAFORGE-EQ",
        ],

        # ── MidSmall IT ──────────────────────────────────────────
        # All mid-cap IT — no large cap anchors needed here
        # Anchors: Mphasis, Coforge, Persistent, LTTS
        # Mid-caps: Cyient, Birlasoft, Mastek, Sonata
        # High-beta: Tanla, Happiest Minds
        "MidSmall IT": [
            "NSE:MPHASIS-EQ",
            "NSE:COFORGE-EQ",
            "NSE:PERSISTENT-EQ",
            "NSE:LTTS-EQ",
            "NSE:CYIENT-EQ",
            "NSE:BSOFT-EQ",
            "NSE:MASTEK-EQ",
            "NSE:SONATSOFTW-EQ",
            "NSE:TANLA-EQ",
            "NSE:HAPPSTMNDS-EQ",
        ],

        # ── MidSmall HC ──────────────────────────────────────────
        # Anchors: Narayana, Rainbow, Fortis, Metropolis
        # Mid-caps: Krsnaa, Vijaya, Thyrocare, Shalby
        # High-beta: Medanta (Global Health), Aster DM
        "MidSmall HC": [
            "NSE:NARAYANHA-EQ",
            "NSE:RAINBOW-EQ",
            "NSE:FORTIS-EQ",
            "NSE:METROPOLIS-EQ",
            "NSE:KRSNAA-EQ",
            "NSE:VIJAYA-EQ",
            "NSE:THYROCARE-EQ",
            "NSE:SHALBY-EQ",
            "NSE:GLOBALHEALTH-EQ",
            "NSE:ASTERDM-EQ",
        ],

        # ── Consumption ──────────────────────────────────────────
        # Anchors: HUL, ITC, Titan, Trent
        # Mid-caps: Marico, Dabur, Emami, Bata
        # High-beta: Zomato, Nykaa
        "Consumption": [
            "NSE:HINDUNILVR-EQ",
            "NSE:ITC-EQ",
            "NSE:TITAN-EQ",
            "NSE:TRENT-EQ",
            "NSE:MARICO-EQ",
            "NSE:DABUR-EQ",
            "NSE:EMAMILTD-EQ",
            "NSE:BATAINDIA-EQ",
            "NSE:ZOMATO-EQ",
            "NSE:NYKAA-EQ",
        ],

        # ── MNC ──────────────────────────────────────────────────
        # Anchors: Siemens, ABB, Honeywell, 3M India
        # Mid-caps: Cummins, Bosch, SKF, Schaeffler
        # High-beta: Timken, Grindwell Norton
        "MNC": [
            "NSE:SIEMENS-EQ",
            "NSE:ABB-EQ",
            "NSE:HONAUT-EQ",
            "NSE:3MINDIA-EQ",
            "NSE:CUMMINSIND-EQ",
            "NSE:BOSCHLTD-EQ",
            "NSE:SKFINDIA-EQ",
            "NSE:SCHAEFFLER-EQ",
            "NSE:TIMKEN-EQ",
            "NSE:GRINDWELL-EQ",
        ],

        # ── Digital ──────────────────────────────────────────────
        # Anchors: TCS, Infy, HCL, Wipro
        # Mid-caps: Zomato, Paytm, Nykaa, IndiaMart
        # High-beta: PB Fintech, Delhivery
        "Digital": [
            "NSE:TCS-EQ",
            "NSE:INFY-EQ",
            "NSE:HCLTECH-EQ",
            "NSE:WIPRO-EQ",
            "NSE:ZOMATO-EQ",
            "NSE:PAYTM-EQ",
            "NSE:NYKAA-EQ",
            "NSE:INDIAMART-EQ",
            "NSE:POLICYBZR-EQ",
            "NSE:DELHIVERY-EQ",
        ],
    }

    # ── Custom Thematic Baskets ──────────────────────────────────
    CUSTOM_THEMES = {

        "Sugar": [
            "NSE:BALRAMCHIN-EQ",
            "NSE:DHAMPUR-EQ",
            "NSE:EIDPARRY-EQ",
            "NSE:TRIVENI-EQ",
            "NSE:RENUKA-EQ",
            "NSE:DWARIKESH-EQ",
            "NSE:UTTAMSUGAR-EQ",
            "NSE:UGAR-EQ",
            "NSE:DHARANI-EQ",
        ],

        "Cap Markets": [
            "NSE:ANGELONE-EQ",
            "NSE:MOTILALOFS-EQ",
            "NSE:HDFCAMC-EQ",
            "NSE:BSE-EQ",
            "NSE:MCX-EQ",
            "NSE:CDSL-EQ",
            "NSE:CAMS-EQ",
            "NSE:NUVAMA-EQ",
            "NSE:360ONE-EQ",
            "NSE:IIFL-EQ",
        ],

        "PSU Capex": [
            "NSE:BEL-EQ",
            "NSE:BHEL-EQ",
            "NSE:RVNL-EQ",
            "NSE:IRFC-EQ",
            "NSE:IRCON-EQ",
            "NSE:NBCC-EQ",
            "NSE:RAILTEL-EQ",
            "NSE:RITES-EQ",
            "NSE:TITAGARH-EQ",
            "NSE:COCHINSHIP-EQ",
        ],

        "EV & Energy": [
            "NSE:TATAMOTORS-EQ",
            "NSE:OLECTRA-EQ",
            "NSE:TATAPOWER-EQ",
            "NSE:ADANIGREEN-EQ",
            "NSE:EXIDEIND-EQ",
            "NSE:AMARA-EQ",
            "NSE:SUZLON-EQ",
            "NSE:INOXWIND-EQ",
            "NSE:CESC-EQ",
            "NSE:KPIL-EQ",
        ],

        "Spec Chem": [
            "NSE:PIDILITIND-EQ",
            "NSE:NAVINFLUOR-EQ",
            "NSE:DEEPAKNTR-EQ",
            "NSE:ATUL-EQ",
            "NSE:FINEORG-EQ",
            "NSE:GALAXYSURF-EQ",
            "NSE:TATACHEM-EQ",
            "NSE:ALKYLAMINE-EQ",
            "NSE:CLEAN-EQ",
            "NSE:PCBL-EQ",
        ],

        "Defence Tech": [
            "NSE:HAL-EQ",
            "NSE:BEL-EQ",
            "NSE:MAZDOCK-EQ",
            "NSE:COCHINSHIP-EQ",
            "NSE:PARAS-EQ",
            "NSE:DATAPATTNS-EQ",
            "NSE:MTAR-EQ",
            "NSE:GRSE-EQ",
            "NSE:AVANTEL-EQ",
            "NSE:IDEAFORGE-EQ",
        ],

        "Hospitals": [
            "NSE:APOLLOHOSP-EQ",
            "NSE:MAXHEALTH-EQ",
            "NSE:FORTIS-EQ",
            "NSE:NARAYANHA-EQ",
            "NSE:RAINBOW-EQ",
            "NSE:METROPOLIS-EQ",
            "NSE:LALPATHLAB-EQ",
            "NSE:KRSNAA-EQ",
            "NSE:THYROCARE-EQ",
            "NSE:VIJAYA-EQ",
        ],

        "Agrochem": [
            "NSE:PI-EQ",
            "NSE:RALLIS-EQ",
            "NSE:DHANUKA-EQ",
            "NSE:BAYERCROP-EQ",
            "NSE:SUMICHEM-EQ",
            "NSE:INSECTICID-EQ",
            "NSE:HERANBA-EQ",
            "NSE:ASTEC-EQ",
        ],

        "Quick Commerce": [
            "NSE:ZOMATO-EQ",
            "NSE:NYKAA-EQ",
            "NSE:TRENT-EQ",
            "NSE:MANYAVAR-EQ",
            "NSE:BATAINDIA-EQ",
            "NSE:MARICO-EQ",
            "NSE:HONASA-EQ",
            "NSE:SAPPHIRE-EQ",
        ],

        "Data Centre": [
            "NSE:NETWEB-EQ",
            "NSE:SYRMA-EQ",
            "NSE:TEJASNET-EQ",
            "NSE:STERLITE-EQ",
            "NSE:HCLTECH-EQ",
            "NSE:LTTS-EQ",
            "NSE:KFIN-EQ",
            "NSE:INDIAMART-EQ",
        ],

        "Jewellery": [
            "NSE:TITAN-EQ",
            "NSE:KALYANKJIL-EQ",
            "NSE:SENCO-EQ",
            "NSE:RAJESHEXPO-EQ",
            "NSE:PCJEWELLER-EQ",
            "NSE:THANGAMAY-EQ",
            "NSE:GOLDIAM-EQ",
            "NSE:KDDL-EQ",
            "NSE:TRIBHOVANDAS-EQ",
        ],

        "Shipping": [
            "NSE:GESHIP-EQ",
            "NSE:SCI-EQ",
            "NSE:COCHINSHIP-EQ",
            "NSE:MAZDOCK-EQ",
            "NSE:CONCOR-EQ",
            "NSE:MAHLOG-EQ",
            "NSE:BLUEDART-EQ",
            "NSE:DELHIVERY-EQ",
        ],

        "Aff Housing": [
            "NSE:AAVAS-EQ",
            "NSE:HOMEFIRST-EQ",
            "NSE:APTUS-EQ",
            "NSE:REPCO-EQ",
            "NSE:CANFINHOME-EQ",
            "NSE:LICHSGFIN-EQ",
            "NSE:HUDCO-EQ",
            "NSE:BAJAJHFL-EQ",
            "NSE:PNBHOUSING-EQ",
        ],

        "Fintech": [
            "NSE:PAYTM-EQ",
            "NSE:POLICYBZR-EQ",
            "NSE:CDSL-EQ",
            "NSE:CAMS-EQ",
            "NSE:KFIN-EQ",
            "NSE:MUTHOOTFIN-EQ",
            "NSE:MANAPPURAM-EQ",
            "NSE:CREDITACC-EQ",
            "NSE:SPANDANA-EQ",
        ],

        "Pharma CDMO": [
            "NSE:SUNPHARMA-EQ",
            "NSE:DRREDDY-EQ",
            "NSE:DIVISLAB-EQ",
            "NSE:LAURUSLABS-EQ",
            "NSE:SUVEN-EQ",
            "NSE:SYNGENE-EQ",
            "NSE:PIRAMALPHA-EQ",
            "NSE:STRIDES-EQ",
            "NSE:GLAND-EQ",
        ],
    }

    BENCHMARK_OPTIONS = {
        "NIFTY":     "NSE:NIFTY50-INDEX",
        "BANKNIFTY": "NSE:NIFTYBANK-INDEX",
        "NIFTY500":  "NSE:NIFTY500-INDEX",
        "MIDCAP":    "NSE:NIFTYMIDCAP150-INDEX",
    }

    WEEKLY_CFG = {"rs": 14, "mom": 5,  "tail": 8, "smooth": 3}
    DAILY_CFG  = {"rs": 10, "mom": 3,  "tail": 8, "smooth": 2}

    MTF_MATRIX = {
        ("Leading",   "Leading"):   (10, "CONFIRMED LEADER",   "🟢 Full position"),
        ("Leading",   "Improving"): (8,  "EARLY ENTRY",        "🔄 Buy on daily turn"),
        ("Leading",   "Weakening"): (5,  "PULLBACK IN TREND",  "⏳ Wait for recovery"),
        ("Leading",   "Lagging"):   (3,  "DIVERGENCE WARNING", "⚠️ Exit longs"),
        ("Improving", "Leading"):   (6,  "SHORT BURST",        "⚡ Aggressive, tight SL"),
        ("Improving", "Improving"): (5,  "RECOVERY BUILDING",  "👁 Watch next week"),
        ("Improving", "Weakening"): (3,  "STALLING",           "❌ Skip"),
        ("Improving", "Lagging"):   (1,  "FALSE RECOVERY",     "❌ Avoid"),
        ("Weakening", "Leading"):   (3,  "DEAD CAT RISK",      "⚠️ Tight SL only"),
        ("Weakening", "Improving"): (2,  "BOUNCE ATTEMPT",     "❌ Skip"),
        ("Weakening", "Weakening"): (2,  "CONFIRMED EXIT",     "🔴 Book profits"),
        ("Weakening", "Lagging"):   (1,  "ACCELERATING WEAK",  "🔴 Short candidate"),
        ("Lagging",   "Leading"):   (2,  "SPIKE ONLY",         "❌ Avoid"),
        ("Lagging",   "Improving"): (2,  "TOO EARLY",          "❌ Wait for weekly"),
        ("Lagging",   "Weakening"): (1,  "CONFIRMED AVOID",    "❌ Stay out"),
        ("Lagging",   "Lagging"):   (0,  "CONFIRMED LAGGARD",  "❌ Absolute avoid"),
    }

    SCORE_COLORS = {
        10: "#00ff88", 8: "#44ff44", 6: "#aaff00",
        5:  "#ffcc00", 3: "#ff8800", 2: "#ff4400",
        1:  "#ff2200", 0: "#aa0000",
    }

    PALETTE = [
        '#00ffff','#ff00ff','#ffff00','#00ff88',
        '#ff6600','#ff4488','#aaaaff','#ffcc00',
        '#00ccff','#ff88aa','#88ff44','#cc88ff',
        '#ff8844','#44ffcc','#ff44cc','#88ccff',
        '#ff99cc','#99ffcc','#ccff99','#ffcc99',
        '#44aaff','#ffaa44','#aa44ff','#44ffaa',
    ]

    PRIME_BTST_COOLDOWN_DAYS = 5
    STOCK_MIN_TURNOVER_CR    = 20.0
    STOCK_EXTENSION_PCT      = 0.03
    STOCK_MIN_PRICE          = 50.0

    def __init__(self, fyers_client):
        self.fyers  = fyers_client
        self.ist_tz = pytz.timezone('Asia/Kolkata')
        os.makedirs(CACHE_DIR, exist_ok=True)

    # ══════════════════════════════════════════════════════════
    # CACHE
    # ══════════════════════════════════════════════════════════

    def _cache_path(self, symbol: str) -> str:
        safe = symbol.replace(":", "_").replace("-", "_")
        return os.path.join(CACHE_DIR, f"{safe}.pkl")

    def _load_cache(self, symbol: str):
        path = self._cache_path(symbol)
        if not os.path.exists(path):
            return None
        if (time.time() - os.path.getmtime(path)) / 3600 > CACHE_TTL_HOURS:
            return None
        try:
            with open(path, "rb") as f:
                return pickle.load(f)
        except Exception:
            return None

    def _save_cache(self, symbol: str, df: pd.DataFrame):
        try:
            with open(self._cache_path(symbol), "wb") as f:
                pickle.dump(df, f)
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════
    # DATA LAYER
    # ══════════════════════════════════════════════════════════

    def _fetch_daily_ohlcv(self, symbol: str,
                            days_back: int = 450) -> pd.DataFrame:
        cached = self._load_cache(symbol)
        if cached is not None:
            return cached

        end_date   = datetime.now(self.ist_tz).replace(tzinfo=None)
        start_date = end_date - timedelta(days=days_back)
        all_candles, chunk_start = [], start_date

        while chunk_start < end_date:
            chunk_end = min(chunk_start + timedelta(days=90), end_date)
            resp = self.fyers.history(data={
                "symbol": symbol, "resolution": "D",
                "date_format": "1",
                "range_from": chunk_start.strftime("%Y-%m-%d"),
                "range_to":   chunk_end.strftime("%Y-%m-%d"),
                "cont_flag": "1"
            })
            if resp.get('s') != 'ok':
                raise ValueError(f"Fyers [{symbol}]: {resp.get('message','')}")
            candles = resp.get('candles', [])
            if candles:
                all_candles.extend(candles)
            chunk_start = chunk_end + timedelta(days=1)
            time.sleep(0.25)

        if not all_candles:
            raise ValueError(f"No data for {symbol}")

        df = pd.DataFrame(
            all_candles,
            columns=['timestamp','open','high','low','close','volume']
        )
        df['date'] = pd.to_datetime(df['timestamp'], unit='s')
        df = df.drop_duplicates('date').sort_values('date').set_index('date')
        df = df[['open','high','low','close','volume']]
        self._save_cache(symbol, df)
        return df

    def _fetch_daily(self, symbol: str, days_back: int = 450) -> pd.Series:
        return self._fetch_daily_ohlcv(symbol, days_back)['close']

    # ══════════════════════════════════════════════════════════
    # BASKET PRICE (thematic themes)
    # ══════════════════════════════════════════════════════════

    def _basket_price(self, symbols: list,
                       stock_data: dict) -> Tuple[pd.Series, dict]:
        frames = {s: stock_data[s] for s in symbols
                  if stock_data.get(s) is not None}
        if not frames:
            raise ValueError("No valid constituent data")

        closes = pd.DataFrame(
            {s: df['close'] for s, df in frames.items()}
        ).ffill(limit=3)
        normed = closes.div(closes.iloc[0]) * 100
        return normed.mean(axis=1), frames

    # ══════════════════════════════════════════════════════════
    # RRG MATH
    # ══════════════════════════════════════════════════════════

    def _compute_rrg(self, sector: pd.Series, benchmark: pd.Series,
                     rs_period: int, mom_period: int,
                     smooth: int = 0) -> Tuple[pd.Series, pd.Series]:
        sector, benchmark = sector.align(benchmark, join='inner')
        rs       = sector / benchmark
        rs_ratio = 100 * (rs / rs.rolling(rs_period).mean())
        rs_mom   = 100 + rs_ratio.pct_change(mom_period) * 100
        if smooth > 1:
            rs_ratio = rs_ratio.ewm(span=smooth, adjust=False).mean()
            rs_mom   = rs_mom.ewm(span=smooth, adjust=False).mean()
        return rs_ratio.dropna(), rs_mom.dropna()

    def _quadrant(self, rsr: float, rsm: float) -> str:
        if rsr > 100 and rsm > 100:  return "Leading"
        if rsr > 100 and rsm <= 100: return "Weakening"
        if rsr <= 100 and rsm > 100: return "Improving"
        return "Lagging"

    def _rotation_dir(self, rsr: pd.Series, rsm: pd.Series) -> str:
        if len(rsr) < 3: return "–"
        dx1 = rsr.iloc[-2] - rsr.iloc[-3]
        dy1 = rsm.iloc[-2] - rsm.iloc[-3]
        dx2 = rsr.iloc[-1] - rsr.iloc[-2]
        dy2 = rsm.iloc[-1] - rsm.iloc[-2]
        return "↻ CW" if (dx1*dy2 - dy1*dx2) < 0 else "↺ CCW"

    def _mtf_score(self, w_quad: str, d_quad: str) -> Tuple[int, str, str]:
        return self.MTF_MATRIX.get((w_quad, d_quad), (0, "UNKNOWN", "–"))

    def _score_color(self, score: int) -> str:
        for t in sorted(self.SCORE_COLORS.keys(), reverse=True):
            if score >= t:
                return self.SCORE_COLORS[t]
        return "#aa0000"

    # ══════════════════════════════════════════════════════════
    # VIX + MARKET REGIME  (silent — no chart presence)
    # ══════════════════════════════════════════════════════════

    def fetch_regime_data(self, bm_daily: pd.Series) -> dict:
        """
        Fetch VIX + breadth indices for background regime check.
        These are NEVER plotted on RRG — background use only.
        Returns dict with quadrant readings.
        """
        regime = {}
        bm_weekly = bm_daily.resample('W-FRI').last().dropna()

        # VIX
        try:
            vix_close  = self._fetch_daily(self.VIX_SYMBOL)
            vix_weekly = vix_close.resample('W-FRI').last().dropna()
            w_rsr, w_rsm = self._compute_rrg(
                vix_weekly, bm_weekly,
                self.WEEKLY_CFG["rs"], self.WEEKLY_CFG["mom"],
                self.WEEKLY_CFG["smooth"]
            )
            d_rsr, d_rsm = self._compute_rrg(
                vix_close, bm_daily,
                self.DAILY_CFG["rs"], self.DAILY_CFG["mom"],
                self.DAILY_CFG["smooth"]
            )
            regime["VIX"] = {
                "d_rsr": d_rsr.iloc[-1],
                "d_rsm": d_rsm.iloc[-1],
                "d_quad": self._quadrant(d_rsr.iloc[-1], d_rsm.iloc[-1]),
                "suppressing": (
                    self._quadrant(d_rsr.iloc[-1], d_rsm.iloc[-1]) == "Leading"
                    and d_rsr.iloc[-1] > self.VIX_SUPPRESS_RSR
                )
            }
        except Exception as e:
            regime["VIX"] = {"suppressing": False, "error": str(e)}

        # Breadth indices
        for name, sym in self.BREADTH_SYMBOLS.items():
            try:
                close  = self._fetch_daily(sym)
                weekly = close.resample('W-FRI').last().dropna()
                d_rsr, d_rsm = self._compute_rrg(
                    close, bm_daily,
                    self.DAILY_CFG["rs"], self.DAILY_CFG["mom"],
                    self.DAILY_CFG["smooth"]
                )
                w_rsr, w_rsm = self._compute_rrg(
                    weekly, bm_weekly,
                    self.WEEKLY_CFG["rs"], self.WEEKLY_CFG["mom"],
                    self.WEEKLY_CFG["smooth"]
                )
                regime[name] = {
                    "d_quad": self._quadrant(d_rsr.iloc[-1], d_rsm.iloc[-1]),
                    "w_quad": self._quadrant(w_rsr.iloc[-1], w_rsm.iloc[-1]),
                    "d_rsr":  round(d_rsr.iloc[-1], 2),
                    "w_rsr":  round(w_rsr.iloc[-1], 2),
                }
            except Exception as e:
                regime[name] = {"d_quad": "Unknown", "w_quad": "Unknown",
                                "error": str(e)}

        return regime

    def print_market_regime(self, regime: dict):
        """
        One-line banner per breadth index + VIX warning.
        Printed at top of every session output.
        """
        quad_icon = {
            "Leading": "🟢", "Improving": "🔵",
            "Weakening": "🟡", "Lagging": "🔴", "Unknown": "⚪"
        }

        print(f"\n{'═' * 70}")
        print("  📊 MARKET REGIME BANNER  (Background — not traded)")
        print(f"{'─' * 70}")

        for name in ["Midcap 150", "Smallcap 250", "Nifty 500"]:
            if name not in regime:
                continue
            r = regime[name]
            d_icon = quad_icon.get(r["d_quad"], "⚪")
            w_icon = quad_icon.get(r["w_quad"], "⚪")
            print(
                f"  {name:<16}  "
                f"Daily: {d_icon} {r['d_quad']:<12}  "
                f"Weekly: {w_icon} {r['w_quad']:<12}  "
                f"D-RSR: {r.get('d_rsr','–')}"
            )

        # VIX line
        vix = regime.get("VIX", {})
        if vix.get("suppressing"):
            print(f"\n  🔴 VIX ALERT: India VIX in Leading quadrant "
                  f"(RSR: {vix.get('d_rsr','–'):.1f}) — "
                  f"PRIME BTST SUPPRESSED TODAY")
        else:
            vix_quad = vix.get("d_quad", "–")
            print(f"\n  ✅ VIX Status: {vix_quad}  — Prime signals active")

        # Regime summary
        breadth_quads = [
            regime.get(n, {}).get("d_quad", "Unknown")
            for n in ["Midcap 150", "Smallcap 250", "Nifty 500"]
        ]
        leading_count = breadth_quads.count("Leading")
        improving_count = breadth_quads.count("Improving")

        if leading_count >= 2:
            regime_msg = "  🟢 BROAD PARTICIPATION — High conviction on Prime signals"
        elif leading_count + improving_count >= 2:
            regime_msg = "  🔵 SELECTIVE BREADTH — Normal position sizing"
        else:
            regime_msg = "  🟡 NARROW BREADTH — Reduce position size on BTST"

        print(f"\n  {regime_msg}")
        print(f"{'═' * 70}\n")

    # ══════════════════════════════════════════════════════════
    # STOCK-LEVEL RS RANKER  (Tier-2)
    # ══════════════════════════════════════════════════════════

    def _rank_stocks(self,
                     symbols:      list,
                     stock_frames: dict,
                     bm_daily:     pd.Series,
                     as_of_date:   pd.Timestamp = None) -> list:
        """
        Rank stocks by RS score with BTST filters applied.
        Works for BOTH sectoral stock pools and thematic baskets.
        """
        ranked = []

        for sym in symbols:
            if sym not in stock_frames or stock_frames[sym] is None:
                continue
            df = stock_frames[sym]

            try:
                if as_of_date is not None:
                    df = df[df.index <= as_of_date]
                if len(df) < 30:
                    continue

                close  = df['close']
                volume = df['volume']
                high   = df['high']

                cur_price = close.iloc[-1]
                if cur_price < self.STOCK_MIN_PRICE:
                    continue

                # Turnover filter
                turnover_cr = (close * volume / 1e7).rolling(20).mean().iloc[-1]
                if pd.isna(turnover_cr) or turnover_cr < self.STOCK_MIN_TURNOVER_CR:
                    continue

                # Extension filter
                high_52w = high.iloc[-252:].max() if len(high) >= 252 else high.max()
                if cur_price >= high_52w * (1 - self.STOCK_EXTENSION_PCT):
                    continue

                # RS computation
                rsr, rsm = self._compute_rrg(
                    close, bm_daily,
                    self.DAILY_CFG["rs"],
                    self.DAILY_CFG["mom"],
                    self.DAILY_CFG["smooth"]
                )
                if rsr.empty:
                    continue

                cur_rsr = rsr.iloc[-1]
                cur_rsm = rsm.iloc[-1]

                if cur_rsr <= 100:
                    continue

                short = sym.replace("NSE:", "").replace("-EQ", "")
                ranked.append({
                    "symbol":      short,
                    "full_symbol": sym,
                    "rs_ratio":    round(cur_rsr, 2),
                    "rs_momentum": round(cur_rsm, 2),
                    "quadrant":    self._quadrant(cur_rsr, cur_rsm),
                    "price":       round(cur_price, 2),
                    "turnover_cr": round(turnover_cr, 1),
                    "high_52w":    round(high_52w, 2),
                    "score":       round(cur_rsr * 0.6 + cur_rsm * 0.4, 2),
                })

            except Exception:
                continue

        ranked.sort(key=lambda x: -x["score"])
        return ranked

    # ══════════════════════════════════════════════════════════
    # OVERLAP DETECTOR
    # ══════════════════════════════════════════════════════════

    def _detect_overlaps(self, prime_records: list) -> dict:
        """
        Find stocks appearing in multiple fired Prime themes on same day.
        Returns dict: {date: {symbol: [theme1, theme2, ...]}}
        Confluence = double confirmation → stronger signal.
        """
        by_date = defaultdict(lambda: defaultdict(list))

        for rec in prime_records:
            if rec.get("btst_flag") != "🔥 PRIME":
                continue
            date = rec["date"]
            for s in (rec.get("prime_stocks") or []):
                by_date[date][s["symbol"]].append(rec["sector"])

        # Filter to only overlapping stocks
        overlaps = {}
        for date, stocks in by_date.items():
            multi = {sym: themes for sym, themes in stocks.items()
                     if len(themes) > 1}
            if multi:
                overlaps[date] = multi

        return overlaps

    # ══════════════════════════════════════════════════════════
    # FETCH — SECTORAL INDICES
    # ══════════════════════════════════════════════════════════

    def fetch_sectoral(self,
                        benchmark_sym: str) -> Tuple[Dict, pd.Series]:
        print(f"\n📡 Fetching SECTORAL indices  [{benchmark_sym}]")
        print("-" * 55)

        print(f"  {'NIFTY50':<22} ... ", end="", flush=True)
        bm_daily  = self._fetch_daily(benchmark_sym)
        bm_weekly = bm_daily.resample('W-FRI').last().dropna()
        print("✓")

        results = {}

        def _process(name_sym):
            name, sym = name_sym
            try:
                daily  = self._fetch_daily(sym)
                weekly = daily.resample('W-FRI').last().dropna()
                w_rsr, w_rsm = self._compute_rrg(
                    weekly, bm_weekly,
                    self.WEEKLY_CFG["rs"], self.WEEKLY_CFG["mom"],
                    self.WEEKLY_CFG["smooth"]
                )
                d_rsr, d_rsm = self._compute_rrg(
                    daily, bm_daily,
                    self.DAILY_CFG["rs"], self.DAILY_CFG["mom"],
                    self.DAILY_CFG["smooth"]
                )
                return name, {
                    "weekly":      {"rs_ratio": w_rsr, "rs_momentum": w_rsm},
                    "daily":       {"rs_ratio": d_rsr, "rs_momentum": d_rsm},
                    "is_thematic": False,
                    "ok":          True,
                }
            except Exception as e:
                return name, {"ok": False, "error": str(e)}

        with ThreadPoolExecutor(max_workers=3) as ex:
            futures = {ex.submit(_process, item): item
                       for item in self.SECTORS.items()}
            for future in as_completed(futures):
                name, result = future.result()
                if result["ok"]:
                    results[name] = result
                    print(f"  {name:<22} ✓")
                else:
                    print(f"  {name:<22} ✗  {result['error']}")
                time.sleep(0.1)

        return results, bm_daily

    # ══════════════════════════════════════════════════════════
    # FETCH — SECTORAL STOCK POOLS
    # ══════════════════════════════════════════════════════════

    def fetch_sector_stocks(self, bm_daily: pd.Series) -> dict:
        """
        Fetch OHLCV for all stocks in SECTOR_STOCKS pools.
        Returns {sector_name: {symbol: DataFrame}}
        """
        print(f"\n📡 Fetching SECTORAL stock pools")
        print("-" * 55)

        # Deduplicate across sectors to avoid double-fetching
        all_syms = set()
        for syms in self.SECTOR_STOCKS.values():
            all_syms.update(syms)

        fetched = {}

        def _fetch_one(sym):
            try:
                df = self._fetch_daily_ohlcv(sym)
                return sym, df
            except Exception as e:
                return sym, None

        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {ex.submit(_fetch_one, sym): sym for sym in all_syms}
            done = 0
            for future in as_completed(futures):
                sym, df = future.result()
                short = sym.replace("NSE:", "").replace("-EQ", "")
                status = "✓" if df is not None else "✗"
                fetched[sym] = df
                done += 1
                if done % 10 == 0 or done == len(all_syms):
                    print(f"  Fetched {done}/{len(all_syms)} stocks...")

        # Map back to sector pools
        sector_stock_frames = {}
        for sector, syms in self.SECTOR_STOCKS.items():
            sector_stock_frames[sector] = {s: fetched.get(s) for s in syms}

        ok_count = sum(1 for v in fetched.values() if v is not None)
        print(f"  ✅ {ok_count}/{len(all_syms)} unique stocks fetched\n")
        return sector_stock_frames

    # ══════════════════════════════════════════════════════════
    # FETCH — CUSTOM THEMES
    # ══════════════════════════════════════════════════════════

    def fetch_themes(self, bm_daily: pd.Series,
                      themes_override: dict = None) -> Dict:
        themes    = themes_override or self.CUSTOM_THEMES
        bm_weekly = bm_daily.resample('W-FRI').last().dropna()

        print(f"\n📡 Fetching THEMATIC baskets  ({len(themes)} themes)")
        print("-" * 55)

        # Deduplicate stock fetches across themes
        all_syms = set()
        for syms in themes.values():
            all_syms.update(syms)

        fetched = {}

        def _fetch_one(sym):
            try:
                return sym, self._fetch_daily_ohlcv(sym)
            except Exception:
                return sym, None

        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {ex.submit(_fetch_one, sym): sym for sym in all_syms}
            done = 0
            for future in as_completed(futures):
                sym, df = future.result()
                fetched[sym] = df
                done += 1
                if done % 20 == 0 or done == len(all_syms):
                    print(f"  Fetched {done}/{len(all_syms)} stocks...")

        results = {}
        for theme_name, symbols in themes.items():
            try:
                stock_data = {s: fetched.get(s) for s in symbols}
                valid_syms = [s for s in symbols if stock_data.get(s) is not None]
                if len(valid_syms) < 3:
                    print(f"  ⚠️  {theme_name}: only {len(valid_syms)} valid — skipped")
                    continue

                basket_daily, frames = self._basket_price(valid_syms, stock_data)
                basket_weekly = basket_daily.resample('W-FRI').last().dropna()

                w_rsr, w_rsm = self._compute_rrg(
                    basket_weekly, bm_weekly,
                    self.WEEKLY_CFG["rs"], self.WEEKLY_CFG["mom"],
                    self.WEEKLY_CFG["smooth"]
                )
                d_rsr, d_rsm = self._compute_rrg(
                    basket_daily, bm_daily,
                    self.DAILY_CFG["rs"], self.DAILY_CFG["mom"],
                    self.DAILY_CFG["smooth"]
                )

                results[theme_name] = {
                    "weekly":       {"rs_ratio": w_rsr, "rs_momentum": w_rsm},
                    "daily":        {"rs_ratio": d_rsr, "rs_momentum": d_rsm},
                    "is_thematic":  True,
                    "symbols":      valid_syms,
                    "stock_frames": frames,
                    "ok":           True,
                }
                print(f"  ✅ {theme_name:<18} ({len(valid_syms)} stocks)")

            except Exception as e:
                print(f"  ❌ {theme_name}: {e}")

        return results

    # ══════════════════════════════════════════════════════════
    # PRIME BTST — TIER 1
    # ══════════════════════════════════════════════════════════

    def _detect_prime_btst(self, records: list,
                            vix_suppressing: bool = False) -> list:
        sector_history = defaultdict(list)
        asc = sorted(records, key=lambda r: r["_dt"])
        last_prime: dict = {}

        for rec in asc:
            sector = rec["sector"]
            dt     = rec["_dt"]
            score  = rec["score"]
            label  = rec["label"]
            hist   = sector_history[sector]

            prev_score = hist[-1]["score"] if hist else None

            rec["btst_flag"] = "⚡ BURST" if label == "SHORT BURST" else ""

            if (score == 10
                    and prev_score is not None
                    and prev_score < 10
                    and not vix_suppressing):

                is_friday   = dt.weekday() == 4
                last        = last_prime.get(sector)
                in_cooldown = (last is not None
                               and (dt - last).days < self.PRIME_BTST_COOLDOWN_DAYS)

                if not is_friday and not in_cooldown:
                    rec["btst_flag"] = "🔥 PRIME"
                    last_prime[sector] = dt

            hist.append(rec)

        return records

    # ══════════════════════════════════════════════════════════
    # PRIME BTST — TIER 2 STOCK ATTACHMENT
    # ══════════════════════════════════════════════════════════

    def _attach_stock_primes(self,
                              records:             list,
                              all_data:            dict,
                              sector_stock_frames: dict,
                              bm_daily:            pd.Series) -> list:
        """
        Attach Tier-2 stock candidates to every Prime record.
        Works for BOTH sectoral indices (uses SECTOR_STOCKS pool)
        and thematic baskets (uses basket stock_frames).
        """
        for rec in records:
            rec["prime_stocks"] = []

            if rec["btst_flag"] != "🔥 PRIME":
                continue

            sector = rec["sector"]
            dt     = rec["_dt"]

            # ── Sectoral index stock pool ────────────────────
            if sector in sector_stock_frames:
                frames  = sector_stock_frames[sector]
                symbols = list(frames.keys())
                ranked  = self._rank_stocks(symbols, frames, bm_daily, dt)
                rec["prime_stocks"] = ranked[:2]

            # ── Thematic basket ──────────────────────────────
            elif sector in all_data and all_data[sector].get("is_thematic"):
                data   = all_data[sector]
                frames = data.get("stock_frames", {})
                syms   = data.get("symbols", [])
                ranked = self._rank_stocks(syms, frames, bm_daily, dt)
                rec["prime_stocks"] = ranked[:2]

        return records

    # ══════════════════════════════════════════════════════════
    # HISTORICAL SIGNALS
    # ══════════════════════════════════════════════════════════

    def historical_signals(self,
                            all_data:            dict,
                            bm_daily:            pd.Series,
                            sector_stock_frames: dict,
                            lookback_days:       int  = 30,
                            vix_suppressing:     bool = False) -> pd.DataFrame:
        records = []

        for name, data in all_data.items():
            d_rsr = data["daily"]["rs_ratio"]
            d_rsm = data["daily"]["rs_momentum"]
            w_rsr = data["weekly"]["rs_ratio"]
            w_rsm = data["weekly"]["rs_momentum"]

            dc = d_rsr.index.intersection(d_rsm.index)
            d_rsr, d_rsm = d_rsr[dc], d_rsm[dc]

            wc = w_rsr.index.intersection(w_rsm.index)
            w_rsr_a, w_rsm_a = w_rsr[wc], w_rsm[wc]

            for dt in d_rsr.index[-lookback_days:]:
                cur_d_rsr = d_rsr.loc[dt]
                cur_d_rsm = d_rsm.loc[dt]
                d_quad    = self._quadrant(cur_d_rsr, cur_d_rsm)

                past_w = w_rsr_a[w_rsr_a.index <= dt]
                if len(past_w) < 2:
                    continue

                cur_w_rsr = past_w.iloc[-1]
                cur_w_rsm = w_rsm_a[w_rsm_a.index <= dt].iloc[-1]
                w_quad    = self._quadrant(cur_w_rsr, cur_w_rsm)

                score, label, action = self._mtf_score(w_quad, d_quad)
                is_thematic = data.get("is_thematic", False)

                records.append({
                    "_dt":         dt,
                    "date":        dt.strftime("%d-%b-%Y"),
                    "sector":      name,
                    "type":        "Thematic" if is_thematic else "Sectoral",
                    "w_quad":      w_quad,
                    "w_rsr":       round(cur_w_rsr, 2),
                    "d_quad":      d_quad,
                    "d_rsr":       round(cur_d_rsr, 2),
                    "d_rsm":       round(cur_d_rsm, 2),
                    "score":       score,
                    "label":       label,
                    "action":      action,
                    "btst_flag":   "",
                    "prime_stocks": [],
                })

        records = self._detect_prime_btst(records, vix_suppressing)
        records = self._attach_stock_primes(
            records, all_data, sector_stock_frames, bm_daily
        )

        df = pd.DataFrame(records)
        if df.empty:
            return df

        df = df.drop(columns=["_dt"])
        return df.sort_values(
            ["date", "score"], ascending=[False, False]
        ).reset_index(drop=True)

    # ══════════════════════════════════════════════════════════
    # PRINT: HISTORICAL SIGNALS
    # ══════════════════════════════════════════════════════════

    def print_historical_signals(self, df: pd.DataFrame,
                                  min_score: int = 5):
        filtered = df[df["score"] >= min_score].copy()
        if filtered.empty:
            print(f"\n  No signals ≥ {min_score}/10 in lookback window.")
            return

        print(f"\n{'═' * 105}")
        print(f"  HISTORICAL MTF SIGNALS  ·  Last 30 Days  "
              f"(Score ≥ {min_score}/10)  ·  AlphaEdge v3")
        print(f"{'═' * 105}")
        print(
            f"  {'Date':<14} {'Type':<10} {'Sector':<16} "
            f"{'Weekly':<12} {'Daily':<12} {'Score':>6}  "
            f"{'Signal':<22} {'Flag':<12}"
        )
        print(f"  {'─' * 100}")

        prev_date = None
        for _, row in filtered.iterrows():
            if row["date"] != prev_date:
                if prev_date is not None:
                    print(f"  {'─' * 100}")
                prev_date = row["date"]

            print(
                f"  {row['date']:<14} {row['type']:<10} "
                f"{row['sector']:<16} {row['w_quad']:<12} "
                f"{row['d_quad']:<12} {row['score']:>4}/10  "
                f"{row['label']:<22} {row['btst_flag']:<12}"
            )

            if row["btst_flag"] == "🔥 PRIME":
                stocks = row.get("prime_stocks") or []
                if stocks:
                    for s in stocks:
                        print(
                            f"  {'':14} {'':10} "
                            f"  🎯 {s['symbol']:<14} "
                            f"RS-R:{s['rs_ratio']:.1f}  "
                            f"RS-M:{s['rs_momentum']:.1f}  "
                            f"[{s['quadrant']}]  "
                            f"₹{s['price']:.0f}  "
                            f"T/O:₹{s['turnover_cr']:.0f}Cr"
                        )
                else:
                    print(f"  {'':36} ℹ️  No stocks passed BTST filters")

        print(f"{'═' * 105}\n")

    # ══════════════════════════════════════════════════════════
    # PRINT: PRIME BTST DEDICATED
    # ══════════════════════════════════════════════════════════

    def print_prime_btst(self, df: pd.DataFrame):
        prime_df = df[df["btst_flag"] == "🔥 PRIME"].copy()

        if prime_df.empty:
            print("\n  ⚠️  No Prime BTST signals in lookback window.\n")
            return

        # Overlap detection
        overlaps = self._detect_overlaps(prime_df.to_dict('records'))

        print(f"\n{'═' * 85}")
        print("  🔥 TWO-TIER PRIME BTST — Last 30 Days  |  AlphaEdge v3")
        print("  Tier 1 → Sector score <10→10 crossover")
        print("  Tier 2 → Top-ranked stocks (RS>100, T/O>₹20Cr, not near 52wH)")
        print("  ◆=Thematic  ●=Sectoral  |  Not Friday  |  5d cooldown")
        print(f"{'═' * 85}")

        prev_date = None
        for idx, (_, row) in enumerate(prime_df.iterrows(), start=1):
            if row["date"] != prev_date:
                if prev_date is not None:
                    print()
                print(f"\n  📅  {row['date']}")
                prev_date = row["date"]

            dot = "◆" if row["type"] == "Thematic" else "●"
            print(
                f"  🔥 {dot} #{idx:<3} {row['sector']:<16} "
                f"[{row['type']}]  "
                f"W:{row['w_quad']:<12} D:{row['d_quad']:<12} "
                f"Score:{row['score']}/10"
            )

            stocks = row.get("prime_stocks") or []
            if stocks:
                print(f"       {'─' * 55}")
                for rank, s in enumerate(stocks, 1):
                    # Check if this stock is a confluence pick
                    day_overlaps = overlaps.get(row["date"], {})
                    confluence = day_overlaps.get(s["symbol"], [])
                    conf_tag = (
                        f"  🔀 CONFLUENCE: {', '.join(confluence)}"
                        if len(confluence) > 1 else ""
                    )
                    print(
                        f"       🎯 #{rank} {s['symbol']:<16} "
                        f"RS-Ratio:{s['rs_ratio']:.1f}  "
                        f"RS-Mom:{s['rs_momentum']:.1f}  "
                        f"[{s['quadrant']}]  "
                        f"₹{s['price']:.0f}  "
                        f"T/O:₹{s['turnover_cr']:.0f}Cr"
                        f"{conf_tag}"
                    )
            else:
                if row["type"] == "Sectoral":
                    print("       ℹ️  No stocks passed filters — "
                          "use NIFTY sector top-2 constituents")
                else:
                    print("       ⚠️  No thematic stocks passed BTST filters")

        # ── Summary ───────────────────────────────────────────
        print(f"\n{'─' * 85}")
        total        = len(prime_df)
        unique_dates = prime_df["date"].nunique()
        sectors_hit  = prime_df["sector"].value_counts()
        stock_count  = sum(
            len(r) for r in prime_df["prime_stocks"]
            if isinstance(r, list)
        )

        # Confluence summary
        all_confluences = []
        for day_data in overlaps.values():
            for sym, themes in day_data.items():
                all_confluences.append((sym, themes))

        print(f"  Total Prime signals   : {total}")
        print(f"  Trading days spanned  : {unique_dates}")
        print(f"  Stock Prime candidates: {stock_count}")
        print(f"  Avg signals/day       : {total/max(unique_dates,1):.1f}")

        if all_confluences:
            print(f"\n  🔀 CONFLUENCE STOCKS (appeared in multiple Prime themes):")
            for sym, themes in all_confluences:
                print(f"     {sym:<16} → {' + '.join(themes)}")

        print(f"\n  Sector frequency:")
        for sec, cnt in sectors_hit.items():
            bar = "▓" * cnt
            print(f"    {sec:<18} {bar}  ({cnt}x)")

        # ── Today's live ──────────────────────────────────────
        if not prime_df.empty:
            today_str    = prime_df["date"].iloc[0]
            today_primes = prime_df[prime_df["date"] == today_str]
            if not today_primes.empty:
                print(f"\n  🟢 LIVE PRIMES  ({today_str}):")
                for _, row in today_primes.iterrows():
                    dot = "◆" if row["type"] == "Thematic" else "●"
                    print(f"    🔥 {dot} {row['sector']:<16} "
                          f"[{row['type']}]")
                    for s in (row.get("prime_stocks") or []):
                        print(f"       🎯 {s['symbol']}  "
                              f"RS:{s['rs_ratio']:.1f}  ₹{s['price']:.0f}")

        print(f"{'═' * 85}\n")

    # ══════════════════════════════════════════════════════════
    # TODAY'S LIVE CHECK
    # ══════════════════════════════════════════════════════════

    def check_today_prime(self,
                           all_data:            dict,
                           bm_daily:            pd.Series,
                           sector_stock_frames: dict,
                           vix_suppressing:     bool = False) -> list:
        today     = datetime.now(self.ist_tz)
        is_friday = today.weekday() == 4

        print(f"\n{'═' * 75}")
        print(f"  🔥 TODAY'S TWO-TIER PRIME BTST  —  {today.strftime('%d %b %Y')}")
        print(f"{'═' * 75}")

        if is_friday:
            print("  ⚠️  FRIDAY — Prime BTST blocked (weekend gap risk)")
            print(f"{'═' * 75}\n")
            return []

        if vix_suppressing:
            print("  🔴 VIX SUPPRESSOR ACTIVE — all Primes blocked today")
            print(f"{'═' * 75}\n")
            return []

        primes = []

        for name, data in all_data.items():
            try:
                d_rsr = data["daily"]["rs_ratio"]
                d_rsm = data["daily"]["rs_momentum"]
                w_rsr = data["weekly"]["rs_ratio"]
                w_rsm = data["weekly"]["rs_momentum"]

                if len(d_rsr) < 2:
                    continue

                dc = d_rsr.index.intersection(d_rsm.index)
                d_rsr, d_rsm = d_rsr[dc], d_rsm[dc]

                cur_d_rsr  = d_rsr.iloc[-1]
                cur_d_rsm  = d_rsm.iloc[-1]
                prev_d_rsr = d_rsr.iloc[-2]
                prev_d_rsm = d_rsm.iloc[-2]

                wc = w_rsr.index.intersection(w_rsm.index)
                cur_w_rsr = w_rsr[wc].iloc[-1]
                cur_w_rsm = w_rsm[wc].iloc[-1]

                today_w_quad = self._quadrant(cur_w_rsr, cur_w_rsm)
                today_d_quad = self._quadrant(cur_d_rsr, cur_d_rsm)
                prev_d_quad  = self._quadrant(prev_d_rsr, prev_d_rsm)

                today_score, _, _ = self._mtf_score(today_w_quad, today_d_quad)
                prev_score, _, _  = self._mtf_score(today_w_quad, prev_d_quad)

                if today_score == 10 and prev_score < 10:
                    is_thematic = data.get("is_thematic", False)

                    # Tier-2 stock ranking
                    prime_stocks = []
                    if is_thematic and "stock_frames" in data:
                        ranked = self._rank_stocks(
                            data["symbols"],
                            data["stock_frames"],
                            bm_daily
                        )
                        prime_stocks = ranked[:2]
                    elif name in sector_stock_frames:
                        frames  = sector_stock_frames[name]
                        ranked  = self._rank_stocks(
                            list(frames.keys()), frames, bm_daily
                        )
                        prime_stocks = ranked[:2]

                    primes.append({
                        "sector":       name,
                        "type":         "Thematic" if is_thematic else "Sectoral",
                        "w_quad":       today_w_quad,
                        "d_quad":       today_d_quad,
                        "score":        today_score,
                        "w_rsr":        round(cur_w_rsr, 2),
                        "d_rsr":        round(cur_d_rsr, 2),
                        "prime_stocks": prime_stocks,
                    })

            except Exception:
                continue

        if primes:
            for p in primes:
                dot = "◆" if p["type"] == "Thematic" else "●"
                print(
                    f"\n  🔥 {dot} {p['sector']:<18} [{p['type']}]  "
                    f"Score:{p['score']}/10"
                )
                print(
                    f"     Weekly:{p['w_quad']:<12} "
                    f"Daily:{p['d_quad']:<12} "
                    f"W-RSR:{p['w_rsr']:.2f}"
                )
                if p["prime_stocks"]:
                    for s in p["prime_stocks"]:
                        print(
                            f"     🎯 {s['symbol']:<16} "
                            f"RS-R:{s['rs_ratio']:.1f}  "
                            f"RS-M:{s['rs_momentum']:.1f}  "
                            f"₹{s['price']:.0f}  "
                            f"T/O:₹{s['turnover_cr']:.0f}Cr"
                        )
                else:
                    print("     ℹ️  No stocks passed BTST filters today")
        else:
            print("  No Prime BTST crossovers today.")

        print(f"\n{'═' * 75}\n")
        return primes

    # ══════════════════════════════════════════════════════════
    # BUILD DASHBOARD
    # ══════════════════════════════════════════════════════════

    def build_dashboard(self,
                         all_data: Dict,
                         mode:     str = "sectoral",
                         w_tail:   int = 8,
                         d_tail:   int = 8) -> Tuple[go.Figure, list]:
        if mode == "sectoral":
            plot_data = {k: v for k, v in all_data.items()
                         if not v.get("is_thematic")}
        elif mode == "thematic":
            plot_data = {k: v for k, v in all_data.items()
                         if v.get("is_thematic")}
        else:
            plot_data = dict(all_data)

        sectors  = list(plot_data.keys())
        mtf_rows = []

        for i, name in enumerate(sectors):
            data  = plot_data[name]
            color = self.PALETTE[i % len(self.PALETTE)]

            w_rsr = data["weekly"]["rs_ratio"]
            w_rsm = data["weekly"]["rs_momentum"]
            wc    = w_rsr.index.intersection(w_rsm.index)
            w_tail_rsr = w_rsr[wc].iloc[-w_tail:]
            w_tail_rsm = w_rsm[wc].iloc[-w_tail:]
            cur_w_rsr  = w_tail_rsr.iloc[-1]
            cur_w_rsm  = w_tail_rsm.iloc[-1]
            w_quad     = self._quadrant(cur_w_rsr, cur_w_rsm)

            d_rsr = data["daily"]["rs_ratio"]
            d_rsm = data["daily"]["rs_momentum"]
            dc    = d_rsr.index.intersection(d_rsm.index)
            d_tail_rsr = d_rsr[dc].iloc[-d_tail:]
            d_tail_rsm = d_rsm[dc].iloc[-d_tail:]
            cur_d_rsr  = d_tail_rsr.iloc[-1]
            cur_d_rsm  = d_tail_rsm.iloc[-1]
            d_quad     = self._quadrant(cur_d_rsr, cur_d_rsm)

            score, label, action = self._mtf_score(w_quad, d_quad)
            sc_color = self._score_color(score)

            is_thematic = data.get("is_thematic", False)
            if is_thematic and "symbols" in data:
                stock_hint = ", ".join(
                    s.replace("NSE:","").replace("-EQ","")
                    for s in data["symbols"][:3]
                ) + "…"
            else:
                stock_hint = name

            mtf_rows.append({
                "name":       name,
                "color":      color,
                "is_thematic": is_thematic,
                "w_quad":     w_quad,
                "w_rsr":      cur_w_rsr,
                "w_rsm":      cur_w_rsm,
                "w_rot":      self._rotation_dir(w_tail_rsr, w_tail_rsm),
                "w_rsr_tail": w_tail_rsr,
                "w_rsm_tail": w_tail_rsm,
                "d_quad":     d_quad,
                "d_rsr":      cur_d_rsr,
                "d_rsm":      cur_d_rsm,
                "d_rot":      self._rotation_dir(d_tail_rsr, d_tail_rsm),
                "d_rsr_tail": d_tail_rsr,
                "d_rsm_tail": d_tail_rsm,
                "score":      score,
                "label":      label,
                "action":     action,
                "sc_color":   sc_color,
                "stock_hint": stock_hint,
            })

        mtf_sorted = sorted(mtf_rows, key=lambda r: -r["score"])

        mode_label = mode.upper()
        fig = make_subplots(
            rows=1, cols=3,
            column_widths=[0.35, 0.35, 0.30],
            subplot_titles=[
                f"<b>Weekly RRG</b>  <span style='color:#555;font-size:9px'>"
                f"Tail:{w_tail}w | RS:14 | Mom:5 | {mode_label}</span>",
                f"<b>Daily RRG</b>  <span style='color:#555;font-size:9px'>"
                f"Tail:{d_tail}d | RS:10 | Mom:3 | {mode_label}</span>",
                "<b>MTF Confirmation</b>  "
                "<span style='color:#555;font-size:9px'>Score 0-10</span>",
            ],
            horizontal_spacing=0.04,
        )

        # ── RRG quadrant backgrounds ──────────────────────────
        for col in [1, 2]:
            quads = [
                (100,115,100,115,"rgba(0,200,80,0.07)",   "LEADING",   107,113,"#00c864"),
                (85, 100,100,115,"rgba(30,120,255,0.07)", "IMPROVING",  93,113,"#4488ff"),
                (85, 100,85, 100,"rgba(220,40,40,0.07)",  "LAGGING",    93, 87,"#ff4444"),
                (100,115,85, 100,"rgba(255,150,0,0.07)",  "WEAKENING", 107, 87,"#ffaa00"),
            ]
            for x0,x1,y0,y1,fill,lbl,lx,ly,lc in quads:
                fig.add_shape(type="rect", row=1, col=col,
                              x0=x0,x1=x1,y0=y0,y1=y1,
                              fillcolor=fill, line_width=0, layer="below")
                fig.add_annotation(
                    row=1, col=col, x=lx, y=ly,
                    text=f"<b>{lbl}</b>", showarrow=False,
                    font=dict(size=8, color=lc, family="DM Mono, monospace")
                )
            for sh in [
                dict(type='line',x0=100,x1=100,y0=85,y1=115,
                     line=dict(color='#333',width=1,dash='dot')),
                dict(type='line',x0=85,x1=115,y0=100,y1=100,
                     line=dict(color='#333',width=1,dash='dot')),
            ]:
                fig.add_shape(**sh, row=1, col=col)

        # ── Plot trails and dots ──────────────────────────────
        for col, tf in [(1, "w"), (2, "d")]:
            for row in mtf_rows:
                rsr_tail = row[f"{tf}_rsr_tail"]
                rsm_tail = row[f"{tf}_rsm_tail"]
                n = len(rsr_tail)
                if n < 2:
                    continue

                for j in range(1, n):
                    alpha = 0.12 + 0.88 * (j / n)
                    width = 0.7  + 1.3  * (j / n)
                    fig.add_trace(go.Scatter(
                        x=[rsr_tail.iloc[j-1], rsr_tail.iloc[j]],
                        y=[rsm_tail.iloc[j-1], rsm_tail.iloc[j]],
                        mode='lines',
                        line=dict(color=row["color"], width=width),
                        opacity=alpha,
                        showlegend=False,
                        hoverinfo='skip',
                    ), row=1, col=col)

                hover = (
                    f"<b>{row['name']}</b>"
                    f"{'  ◆Thematic' if row['is_thematic'] else '  ●Sectoral'}<br>"
                    f"Quadrant : {row[f'{tf}_quad']}<br>"
                    f"RS-Ratio : {row[f'{tf}_rsr']:.2f}<br>"
                    f"RS-Mom   : {row[f'{tf}_rsm']:.2f}<br>"
                    f"Rotation : {row[f'{tf}_rot']}<br>"
                    f"MTF Score: {row['score']}/10<br>"
                    f"Signal   : {row['label']}<br>"
                    f"Stocks   : {row['stock_hint']}"
                )

                fig.add_trace(go.Scatter(
                    x=[row[f"{tf}_rsr"]], y=[row[f"{tf}_rsm"]],
                    mode='markers+text',
                    name=row["name"] if col == 1 else None,
                    showlegend=(col == 1),
                    marker=dict(
                        size=8 + row["score"] * 1.2,
                        color=row["color"],
                        line=dict(color=row["sc_color"], width=2.5),
                        symbol='diamond' if row["is_thematic"] else 'circle',
                    ),
                    text=[row["name"]],
                    textposition='top right',
                    textfont=dict(size=8, color=row["color"],
                                  family="DM Mono, monospace"),
                    hovertemplate=hover + "<extra></extra>",
                ), row=1, col=col)

        # ── MTF Table ─────────────────────────────────────────
        quad_color_map = {
            "Leading": "#00c864", "Improving": "#4488ff",
            "Weakening": "#ffaa00", "Lagging": "#ff4444",
        }

        def hex_rgba(h, a=0.2):
            h = h.lstrip('#')
            r, g, b = int(h[0:2],16), int(h[2:4],16), int(h[4:6],16)
            return f"rgba({r},{g},{b},{a})"

        tbl_names  = [r["name"]   for r in mtf_sorted]
        tbl_types  = ["◆" if r["is_thematic"] else "●" for r in mtf_sorted]
        tbl_wq     = [r["w_quad"] for r in mtf_sorted]
        tbl_dq     = [r["d_quad"] for r in mtf_sorted]
        tbl_scores = [f"{r['score']}/10" for r in mtf_sorted]
        tbl_labels = [r["label"]  for r in mtf_sorted]

        fig.add_trace(go.Table(
            domain=dict(x=[0.72, 1.0], y=[0.0, 1.0]),
            header=dict(
                values=["<b>Sector/Theme</b>","<b>T</b>",
                        "<b>Weekly</b>","<b>Daily</b>",
                        "<b>Score</b>","<b>Signal</b>"],
                fill_color="#161b22",
                font=dict(color="#e6edf3", size=7,
                          family="DM Mono, monospace"),
                align="center", line_color="#30363d", height=20,
            ),
            cells=dict(
                values=[tbl_names, tbl_types, tbl_wq, tbl_dq,
                        tbl_scores, tbl_labels],
                fill_color=[
                    ["#0d1117"] * len(mtf_sorted),
                    ["#0d1117"] * len(mtf_sorted),
                    [hex_rgba(quad_color_map.get(q,"#333")) for q in tbl_wq],
                    [hex_rgba(quad_color_map.get(q,"#333")) for q in tbl_dq],
                    [hex_rgba(r["sc_color"], 0.25) for r in mtf_sorted],
                    ["#0d1117"] * len(mtf_sorted),
                ],
                font=dict(
                    color=[
                        [r["color"]  for r in mtf_sorted],
                        ["#888888"]  * len(mtf_sorted),
                        [quad_color_map.get(q,"#888") for q in tbl_wq],
                        [quad_color_map.get(q,"#888") for q in tbl_dq],
                        [r["sc_color"] for r in mtf_sorted],
                        [r["sc_color"] for r in mtf_sorted],
                    ],
                    size=7, family="DM Mono, monospace"
                ),
                align=["left","center","center","center","center","left"],
                line_color="#21262d", height=18,
            )
        ))

        # ── Action strip ──────────────────────────────────────
        top5 = [r for r in mtf_sorted if r["score"] >= 5][:5]
        if top5:
            parts = []
            for r in top5:
                tag = " 🔥" if r["score"] == 10 else (
                    " ⚡" if r["label"] == "SHORT BURST" else ""
                )
                parts.append(
                    f"<span style='color:{r['sc_color']}'>"
                    f"<b>{r['name']}</b>[{r['score']}/10]{tag}"
                    f"</span>"
                )
            action_text = "  │  ".join(parts)
        else:
            action_text = "<span style='color:#666'>No high-conviction sectors</span>"

        now_str = datetime.now().strftime("%d %b %Y  %H:%M")
        fig.update_layout(
            title=dict(
                text=(
                    f"<b>NSE MTF SECTOR ROTATION  ·  AlphaEdge  v3</b>"
                    f"<br><span style='font-size:10px;color:#555'>"
                    f"Mode:{mode_label}  |  Weekly 8w + Daily 8d  |  "
                    f"◆=Thematic  ●=Sectoral  |  VIX=silent suppressor  |  "
                    f"Updated:{now_str}"
                    f"</span>"
                    f"<br><span style='font-size:9px;color:#444'>"
                    f"TOP: {action_text}</span>"
                ),
                font=dict(color='#e6edf3', size=13,
                          family='DM Mono, monospace'),
                x=0.01, y=0.99, xanchor='left', yanchor='top'
            ),
            paper_bgcolor="#0d1117",
            plot_bgcolor="#0d1117",
            font=dict(color="#8b949e", family="DM Mono, monospace"),
            xaxis=dict(title="RS-Ratio →", range=[85,115],
                       zeroline=False, gridcolor="#161b22",
                       tickfont=dict(color="#555",size=8)),
            xaxis2=dict(title="RS-Ratio →", range=[85,115],
                        zeroline=False, gridcolor="#161b22",
                        tickfont=dict(color="#555",size=8)),
            yaxis=dict(title="↑ RS-Mom", range=[85,115],
                       zeroline=False, gridcolor="#161b22",
                       tickfont=dict(color="#555",size=8)),
            yaxis2=dict(title="↑ RS-Mom", range=[85,115],
                        zeroline=False, gridcolor="#161b22",
                        tickfont=dict(color="#555",size=8)),
            legend=dict(
                bgcolor="#161b22", bordercolor="#30363d",
                borderwidth=1,
                font=dict(size=7, color="#8b949e"),
                x=0.695, y=1, xanchor='right', orientation='v',
            ),
            height=720,
            margin=dict(l=50, r=10, t=130, b=50),
            hovermode='closest',
        )

        for ann in fig['layout']['annotations']:
            ann['font'] = dict(size=11, color='#8b949e',
                               family='DM Mono, monospace')

        return fig, mtf_sorted

    # ══════════════════════════════════════════════════════════
    # CONSOLE SUMMARY
    # ══════════════════════════════════════════════════════════

    def print_summary(self, mtf_sorted: list, mode: str = "all"):
        print(f"\n{'═' * 105}")
        print(
            f"  MTF SECTOR ROTATION SUMMARY  — "
            f"{datetime.now().strftime('%d %b %Y')}  |  Mode:{mode.upper()}"
        )
        print(f"{'═' * 105}")
        print(
            f"  {'T':<4} {'Sector/Theme':<18} {'Weekly':<12} "
            f"{'Daily':<12} {'Score':>7}  {'Signal'}"
        )
        print(f"  {'─' * 100}")

        for r in mtf_sorted:
            dot       = "◆" if r["is_thematic"] else "●"
            score_bar = "█" * r["score"] + "░" * (10 - r["score"])
            print(
                f"  {dot:<4} {r['name']:<18} {r['w_quad']:<12} "
                f"{r['d_quad']:<12} {r['score']:>4}/10  "
                f"[{score_bar}]  {r['label']}"
            )

        print(f"\n{'─' * 105}")
        print("  HIGH-CONVICTION CALLS (Score ≥ 5):")
        for r in mtf_sorted:
            if r["score"] >= 5:
                dot  = "◆" if r["is_thematic"] else "●"
                tag  = " 🔥 PRIME-READY" if r["score"] == 10 else ""
                tag += " ⚡ BTST" if r["label"] == "SHORT BURST" else ""
                print(
                    f"  ▶ {dot} {r['name']:<18} [{r['score']}/10]  "
                    f"{r['label']}{tag}"
                )
        print(f"{'═' * 105}\n")

    # ══════════════════════════════════════════════════════════
    # MAIN RUN
    # ══════════════════════════════════════════════════════════

    def run(self):

        # ── Mode ──────────────────────────────────────────────
        print("\n📌 DASHBOARD MODE")
        print("  1 → Sectoral  (NIFTY indices + curated 10-stock pools)")
        print("  2 → Thematic  (Custom baskets — 15 themes)")
        print("  3 → All       (Sectoral + Thematic combined)")
        mode_input = input("  Select [default=3]: ").strip()
        mode = {"1":"sectoral","2":"thematic","3":"all"}.get(mode_input, "all")
        print(f"  → Mode: {mode.upper()}\n")

        # ── Benchmark ─────────────────────────────────────────
        print("📌 BENCHMARK")
        for k in self.BENCHMARK_OPTIONS:
            print(f"  {k}")
        bench_input = input("  Enter [default=NIFTY]: ").strip().upper()
        bench_sym   = self.BENCHMARK_OPTIONS.get(bench_input, self.BENCHMARK)
        print(f"  → {bench_sym}\n")

        # ── Tail ──────────────────────────────────────────────
        print("📐 TAIL LENGTH")
        w_in  = input("  Weekly tail [default=8]: ").strip()
        d_in  = input("  Daily tail  [default=8]: ").strip()
        w_tail = int(w_in) if w_in.isdigit() else 8
        d_tail = int(d_in) if d_in.isdigit() else 8

        # ── Fetch sectoral indices ────────────────────────────
        all_data, bm_daily = self.fetch_sectoral(bench_sym)

        # ── Fetch market regime (silent) ──────────────────────
        print("\n📊 Fetching market regime data (VIX + breadth)...")
        regime = self.fetch_regime_data(bm_daily)
        vix_suppressing = regime.get("VIX", {}).get("suppressing", False)

        # ── Print regime banner ───────────────────────────────
        self.print_market_regime(regime)

        # ── Fetch sectoral stock pools ────────────────────────
        print("📦 Fetching sectoral stock pools for Tier-2 ranking...")
        sector_stock_frames = self.fetch_sector_stocks(bm_daily)

        # ── Fetch thematic ────────────────────────────────────
        theme_data = {}
        if mode in ("thematic", "all"):
            print(f"\n⚠️  Thematic fetch: ~150 stocks, 10-20 min first run.")
            proceed = input("  Proceed? [Y/n]: ").strip().lower()
            if proceed != 'n':
                theme_data = self.fetch_themes(bm_daily)
                all_data.update(theme_data)

        if not all_data:
            print("\n❌ No data fetched.")
            return

        # ── Build dashboard ───────────────────────────────────
        print(f"\n📊 Building dashboard  (mode: {mode})...")
        fig, mtf_sorted = self.build_dashboard(
            all_data, mode=mode, w_tail=w_tail, d_tail=d_tail
        )

        self.print_summary(mtf_sorted, mode)

        # ── Today's live Prime ────────────────────────────────
        print("🔥 Checking today's Two-Tier Prime BTST...")
        self.check_today_prime(
            all_data, bm_daily, sector_stock_frames, vix_suppressing
        )

        # ── Historical ────────────────────────────────────────
        print("📅 Computing 30-day signal history...")
        hist_df = self.historical_signals(
            all_data, bm_daily, sector_stock_frames,
            lookback_days=30, vix_suppressing=vix_suppressing
        )

        self.print_historical_signals(hist_df, min_score=5)
        self.print_prime_btst(hist_df)

        # ── Save ──────────────────────────────────────────────
        fig.show()

        ts        = datetime.now().strftime("%Y%m%d_%H%M%S")
        html_out  = f"rrg_mtf_v3_{ts}_{mode}.html"
        csv_all   = f"signals_v3_{ts}.csv"
        csv_prime = f"prime_btst_v3_{ts}.csv"

        fig.write_html(html_out)
        print(f"💾 Dashboard   → {html_out}")

        if not hist_df.empty:
            export = hist_df.copy()
            export["prime_stocks"] = export["prime_stocks"].apply(
                lambda lst: " | ".join(
                    f"{s['symbol']}(RS:{s['rs_ratio']})"
                    for s in (lst or [])
                )
            )
            export.to_csv(csv_all, index=False)
            print(f"📄 All signals → {csv_all}")

            prime_df = hist_df[hist_df["btst_flag"] == "🔥 PRIME"].copy()
            if not prime_df.empty:
                prime_df["prime_stocks"] = prime_df["prime_stocks"].apply(
                    lambda lst: " | ".join(
                        f"{s['symbol']}(RS:{s['rs_ratio']})"
                        for s in (lst or [])
                    )
                )
                prime_df.to_csv(csv_prime, index=False)
                print(f"🔥 Prime BTST  → {csv_prime}")

        print()
        return fig, mtf_sorted, hist_df


# ═══════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    fyers     = authenticate()
    dashboard = MTFRRGDashboard(fyers)
    dashboard.run()

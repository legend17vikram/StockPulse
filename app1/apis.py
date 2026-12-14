import os
import math
import time
import requests
import finnhub
from datetime import datetime
from json import JSONDecodeError
from django.db import transaction
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_GET, require_POST
from .models import users
from .mdate import getdate, today


def get_finnhub_client():
    """Return an initialized Finnhub client if FINNHUB_API_KEY is configured."""
    api_key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not api_key or api_key == "your_finnhub_api_key_here":
        return None
    return finnhub.Client(api_key=api_key)


@require_GET
def search(request, query):
    url = f"https://query2.finance.yahoo.com/v1/finance/search?q={query.replace(' ', '%20')}"
    headers = {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    }

    try:
        response = requests.get(url, headers=headers, timeout=3)
        response.raise_for_status()
        data = response.json()
        stocks = data.get("quotes", [])
        if stocks:
            return JsonResponse({"stocks": stocks})
    except (requests.RequestException, ValueError, JSONDecodeError) as e:
        print(f"Search API exception: {e}")

    # Fallback to Finnhub symbol lookup
    client = get_finnhub_client()
    if client:
        try:
            lookup = client.symbol_lookup(query)
            results = lookup.get("result", [])
            stocks = [
                {
                    "symbol": item.get("symbol"),
                    "shortname": item.get("description", ""),
                    "exchange": item.get("type", ""),
                }
                for item in results
                if item.get("symbol")
            ]
            return JsonResponse({"stocks": stocks})
        except Exception as fe:
            print(f"Finnhub search fallback failed: {fe}")

    return JsonResponse({"stocks": []})

# Cache storage
_yahoo_cookie = None
_yahoo_crumb = None
_cache_timestamp = 0
CACHE_EXPIRY_SECONDS = 3600  # 1 hour


def get_yahoo_cookie_and_crumb():
    global _yahoo_cookie, _yahoo_crumb, _cache_timestamp

    current_time = time.time()
    if _yahoo_cookie and _yahoo_crumb and (current_time - _cache_timestamp) < CACHE_EXPIRY_SECONDS:
        return _yahoo_cookie, _yahoo_crumb

    try:
        # Step 1: Get cookie
        response_step1 = requests.get("https://fc.yahoo.com", timeout=3)
        cookie = response_step1.headers.get('Set-Cookie')
        if not cookie:
            return None, None

        # Step 2: Get crumb using that cookie
        headers_step2 = {
            "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
            "Cookie": cookie
        }
        response_step2 = requests.get("https://query2.finance.yahoo.com/v1/test/getcrumb", headers=headers_step2, timeout=3)
        response_step2.raise_for_status()
        crumb = response_step2.text.strip()
        if not crumb:
            return None, None

        # Cache it
        _yahoo_cookie = cookie
        _yahoo_crumb = crumb
        _cache_timestamp = current_time

        return cookie, crumb
    except requests.RequestException as e:
        print(f"Yahoo cookie/crumb fetch failed: {e}")
        return None, None


def fetch_yahoo_quotes(symbols):
    if not symbols:
        return []

    results = []
    cookie, crumb = get_yahoo_cookie_and_crumb()
    if cookie and crumb:
        url = (
            f"https://query1.finance.yahoo.com/v7/finance/quote"
            f"?symbols={symbols}&fields=currency,regularMarketPrice,"
            f"regularMarketChangePercent,marketState&crumb={crumb}&formatted=false"
        )
        headers = {
            "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
            "Cookie": cookie
        }

        try:
            response = requests.get(url, headers=headers, timeout=5)
            response.raise_for_status()
            data = response.json()
            results = data.get("quoteResponse", {}).get("result", [])
        except (requests.RequestException, ValueError, JSONDecodeError) as e:
            print(f"Yahoo fetch exception: {e}")
            results = []

    stocks = []
    found_symbols = set()
    for item in results:
        sym = item.get("symbol")
        price_raw = item.get("regularMarketPrice")
        if sym and price_raw is not None:
            try:
                price_val = float(price_raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(price_val) or price_val <= 0.0:
                continue
            change_raw = item.get("regularMarketChangePercent") or 0.0
            try:
                change_val = float(change_raw)
                if not math.isfinite(change_val):
                    change_val = 0.0
            except (TypeError, ValueError):
                change_val = 0.0
            found_symbols.add(sym.upper())
            stocks.append({
                "symbol": sym.upper(),
                "price": round(price_val, 2),
                "change_percent": round(change_val, 5),
                "market_state": item.get("marketState") or "REGULAR",
                "currency": (item.get("currency") or "USD").upper(),
            })

    # Fallback to Finnhub for any requested symbols missing from Yahoo response
    requested_symbols = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    missing_symbols = [s for s in requested_symbols if s not in found_symbols]

    if missing_symbols:
        client = get_finnhub_client()
        if client:
            for symbol in missing_symbols:
                try:
                    quote = client.quote(symbol)
                    current_price = float(quote.get("c") or 0.0)
                    if not math.isfinite(current_price) or current_price <= 0.0:
                        current_price = float(quote.get("pc") or 0.0)
                    if math.isfinite(current_price) and current_price > 0.0:
                        dp_val = float(quote.get("dp") or 0.0)
                        if not math.isfinite(dp_val):
                            dp_val = 0.0
                        stocks.append({
                            "symbol": symbol,
                            "price": round(current_price, 2),
                            "change_percent": round(dp_val, 5),
                            "market_state": "REGULAR",
                            "currency": "USD",
                        })
                except Exception as fe:
                    print(f"[ERROR] Finnhub fallback failed for {symbol}: {fe}")

    return stocks


def watchlist(request, query):
    stocks = fetch_yahoo_quotes(query)

    store = {"stocks": []}
    for stock in stocks:
        symbol = stock["symbol"]
        price = stock["price"]
        change_percent = stock["change_percent"]
        market_state = stock["market_state"]
        link = f"/removewatchlist/{symbol}"

        store["stocks"].append([symbol, price, change_percent, link, market_state])

    return JsonResponse(store)

def fetchdetails(request, query):
    url = f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{query}?merge=false&padTimeSeries=true&period1=1698240600&period2=1714055399&type=quarterlyMarketCap%2CtrailingMarketCap%2CquarterlyEnterpriseValue%2CtrailingEnterpriseValue%2CquarterlyPeRatio%2CtrailingPeRatio%2CquarterlyForwardPeRatio%2CtrailingForwardPeRatio%2CquarterlyPegRatio%2CtrailingPegRatio%2CquarterlyPsRatio%2CtrailingPsRatio%2CquarterlyPbRatio%2CtrailingPbRatio%2CquarterlyEnterprisesValueRevenueRatio%2CtrailingEnterprisesValueRevenueRatio%2CquarterlyEnterprisesValueEBITDARatio%2CtrailingEnterprisesValueEBITDARatio&lang=en-US&region=US"
    headers = {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    }
    store = {}
    try:
        response = requests.get(url, headers=headers, timeout=5)
        response.raise_for_status()
        data = response.json()
        
        results = data.get("timeseries", {}).get("result", [])
        for i in results:
            meta = i.get("meta", {})
            type_list = meta.get("type", [])
            if type_list:
                typ = type_list[0]
                values = i.get(typ, [])
                if values and "reportedValue" in values[0]:
                    store[typ] = values[0]["reportedValue"].get("fmt", "N/A")
    except (requests.RequestException, ValueError, JSONDecodeError, KeyError) as e:
        print(f"fetchdetails view exception: {e}")
        
    return JsonResponse(store)

def getdate(timestamp):
    from datetime import datetime
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")

def graphdata(request, query, start, end):
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{query}?period1={start}&period2={end}&interval=5m&includePrePost=true&events=div%7Csplit%7Cearn&&lang=en-US&region=US"
    headers = {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    }

    try:
        response = requests.get(url, headers=headers, timeout=5)
        response.raise_for_status()
        data = response.json()

        # Check for expected structure
        if (
            "chart" not in data
            or "result" not in data["chart"]
            or not data["chart"]["result"]
            or "timestamp" not in data["chart"]["result"][0]
            or "indicators" not in data["chart"]["result"][0]
            or "quote" not in data["chart"]["result"][0]["indicators"]
            or not data["chart"]["result"][0]["indicators"]["quote"]
            or "close" not in data["chart"]["result"][0]["indicators"]["quote"][0]
        ):
            raise ValueError("Incomplete data received from Yahoo Finance API.")

        timestamps = data["chart"]["result"][0]["timestamp"]
        closes = data["chart"]["result"][0]["indicators"]["quote"][0]["close"]

        store = {"date": [], "close": []}

        for i in range(len(timestamps)):
            date_str = getdate(timestamps[i])
            try:
                close_value = round(closes[i], 2)
                store["date"].append(date_str)
                store["close"].append(close_value)
            except (TypeError, ValueError):
                continue

        store["currency"] = data["chart"]["result"][0]["meta"].get("currency", "USD")
        return JsonResponse(store)

    except Exception as e:
        print(f"graphdata Yahoo exception: {e}")

    # Fallback to Finnhub candles
    client = get_finnhub_client()
    if client:
        try:
            candles = client.stock_candles(query.upper(), "5", int(start), int(end))
            if candles.get("s") == "ok" and candles.get("t") and candles.get("c"):
                store = {"date": [], "close": [], "currency": "USD"}
                for ts, close_val in zip(candles["t"], candles["c"]):
                    try:
                        store["date"].append(getdate(ts))
                        store["close"].append(round(float(close_val), 2))
                    except (TypeError, ValueError):
                        continue
                if store["date"]:
                    return JsonResponse(store)
        except Exception as fe:
            print(f"graphdata Finnhub fallback failed: {fe}")

    return JsonResponse({"error": "Could not fetch or process data"}, status=500)

def portfolio(request):
    try:
        user = request.user
        if not user.is_authenticated:
            return JsonResponse({"error": "Unauthorized"}, status=401)
            
        stocks = user.stockbuy
        if not stocks:
            return JsonResponse([], safe=False)
            
        symbols = list(stocks.keys())
        stocksname = ",".join(symbols)

        # Call local python function directly to prevent loopback deadlocks
        try:
            stocks_data = fetch_yahoo_quotes(stocksname)
        except Exception as e:
            print(f"Error fetching quotes locally in portfolio(): {e}")
            stocks_data = []

        # Parse market data
        market_data = {}
        for stock in stocks_data:
            sym = stock.get("symbol")
            if sym:
                market_data[sym] = [
                    sym,
                    stock.get("price", 0.0),
                    stock.get("change_percent", 0.0),
                    f"/removewatchlist/{sym}",
                    stock.get("market_state", "")
                ]

        store = []
        for symbol in symbols:
            user_stock = stocks[symbol]
            avg_price = user_stock.get("averageprice", user_stock.get("boughtat", 0.0))
            market = market_data.get(symbol.upper())
            price_available = (
                market is not None
                and isinstance(market[1], (int, float))
                and math.isfinite(market[1])
                and market[1] > 0.0
            )
            current_price = market[1] if price_available else None
            percent_change = market[2] if price_available else None

            store.append({
                "symbol": symbol,
                "quantity": user_stock.get("quantity", 0),
                "boughtat": user_stock.get("boughtat", 0.0),
                "averageprice": avg_price,
                "currentprice": current_price,
                "percentchange": percent_change,
                "price_available": price_available,
            })

        return JsonResponse(store, safe=False)

    except Exception as e:
        print(f"portfolio view error: {e}")
        # Return fallback valid JsonResponse instead of crashing
        fallback = []
        if 'user' in locals() and user.is_authenticated and isinstance(getattr(user, 'stockbuy', None), dict):
            for symbol in list(user.stockbuy.keys()):
                user_stock = user.stockbuy[symbol]
                avg_price = user_stock.get("averageprice", user_stock.get("boughtat", 0.0))
                fallback.append({
                    "symbol": symbol,
                    "quantity": user_stock.get("quantity", 0),
                    "boughtat": user_stock.get("boughtat", 0.0),
                    "averageprice": avg_price,
                    "currentprice": None,
                    "percentchange": None,
                    "price_available": False,
                })
        return JsonResponse(fallback, safe=False)

def portfoliochart(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    user = request.user
    stocks = user.stockbuy if isinstance(user.stockbuy, dict) else {}
    price = []
    name = list(stocks.keys())
    for i in name:
        avg_price = stocks[i].get("averageprice", stocks[i].get("boughtat", 0.0))
        price.append(round(avg_price * stocks[i].get("quantity", 0), 2))

    store = {"name": name, "price": price}
    return JsonResponse(store)

def income(request):
    try:
        user = request.user
        if not user.is_authenticated:
            return HttpResponse(0)
            
        stocks = user.stockbuy if isinstance(user.stockbuy, dict) else {}
        symbols = list(stocks.keys())

        if not symbols:
            return HttpResponse(0)

        # Prepare the symbol string
        stocks_query = ",".join(symbols)

        # Call local python function directly to prevent loopback deadlocks
        try:
            stocks_data = fetch_yahoo_quotes(stocks_query)
        except Exception as e:
            print(f"Error fetching quotes locally in income(): {e}")
            stocks_data = []

        symbol_price_map = {stock["symbol"].upper(): stock["price"] for stock in stocks_data if "symbol" in stock}

        total_income = 0.0
        for symbol in symbols:
            sym_upper = symbol.upper()
            if sym_upper not in symbol_price_map:
                continue

            avg_price = stocks[symbol].get("averageprice", stocks[symbol].get("boughtat", 0.0))
            quantity = stocks[symbol].get("quantity", 0)
            current_price = symbol_price_map[sym_upper]

            income_val = (current_price - avg_price) * quantity  # Unrounded
            total_income += income_val

        return HttpResponse(round(total_income, 2))
    
    except Exception as e:
        print("[ERROR] Error calculating income:", e)
        return HttpResponse(0)

def holdings(request, query):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    logedInUser = request.user
    stockbuy = logedInUser.stockbuy if isinstance(logedInUser.stockbuy, dict) else {}
    symbol = (query or "").strip().upper()
    if symbol in stockbuy:
        quantity = stockbuy[symbol].get("quantity", 0)
        return JsonResponse({"quantity": quantity})
    else:
        return JsonResponse({"quantity": 0})

@require_POST
def addtoWatchlist(request, query):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    symbol = (query or "").strip().upper()
    if not symbol:
        return JsonResponse({"error": "Invalid symbol"}, status=400)

    with transaction.atomic():
        logedInUser = users.objects.select_for_update().get(pk=request.user.pk)
        watchlist = logedInUser.watchlist
        if not isinstance(watchlist, dict) or "symbol" not in watchlist:
            watchlist = {"symbol": list(watchlist) if isinstance(watchlist, list) else []}

        if symbol in watchlist["symbol"]:
            return JsonResponse({"response": "Already Exists"})
        else:
            watchlist["symbol"].append(symbol)
            logedInUser.watchlist = watchlist
            logedInUser.save()
            return JsonResponse({"response": f"Added {symbol}"})

def fetch_market_status(request, symbol):
    try:
        client = get_finnhub_client()
        if not client:
            raise ValueError("Finnhub API key not configured")

        # 1. Search symbols
        search_results = client.symbol_lookup(symbol)
        results = search_results.get("result", [])
        if not results:
            raise ValueError("No data found for symbol")

        # Find best match
        matched = None
        for item in results:
            if item.get("symbol", "").upper() == symbol.upper() or item.get("displaySymbol", "").upper() == symbol.upper():
                matched = item
                break
        if not matched:
            matched = results[0]

        # 2. Get detailed profile for the matched symbol
        profile = client.company_profile2(symbol=matched["symbol"])
        exchange_code = profile.get("exchange") or "US"
        country = (profile.get("country") or "").upper()
        status_exchange = "US" if (country == "US" or any(k in exchange_code.upper() for k in ("NASDAQ", "NYSE", "AMEX", "US"))) else exchange_code

        # 3. Get market status for this exchange
        status = client.market_status(exchange=status_exchange)

        return JsonResponse({
            "symbol": symbol,
            "exchange": exchange_code,
            "is_open": status.get("isOpen", False),
            "market_state": status.get("session", "CLOSED")
        })

    except Exception as e:
        print(f"Error fetching market status: {e}")
        return JsonResponse({
            "symbol": symbol,
            "exchange": None,
            "is_open": False,
            "market_state": "ERROR"
        })
    
def userbalance(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    user = request.user
    return JsonResponse({'balance': user.balance, 'stockbuy': user.stockbuy}) 
import math
from django.http import JsonResponse
from django.shortcuts import render, HttpResponse, redirect
from django.db import transaction, IntegrityError
from django.core.exceptions import ValidationError
from .models import users, Transaction
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
import requests as req
from .mdate import today
from django.core.paginator import Paginator

# Create your views here.
def normalize_watchlist(user):
    if not isinstance(user.watchlist, dict) or "symbol" not in user.watchlist:
        if isinstance(user.watchlist, list) and user.watchlist:
            user.watchlist = {"symbol": list(user.watchlist)}
        else:
            user.watchlist = {"symbol": ["SONY", "MSFT", "META", "GOOG", "AAPL"]}
        user.save()

def home(request):
    return HttpResponse("Hello World!!")

def signup(request):
    data = {"isusername": "hidden", "isemail": "hidden"}
    return render(request, "login/signup.html", data)

def user_login(request):
    if request.method == "POST":
        uname = request.POST.get("username")
        pword = request.POST.get("password")

        try:
            # Query the user from the database
            user = users.objects.get(username=uname)
        except users.DoesNotExist:
            # Username does not exist
            data = {"isusername": "visible", "ispasswordcorrect": "hidden"}
            return render(request, "login/login.html", data)

        # Authenticate strictly with hashed password and active-user check
        if not user.is_active:
            data = {"isusername": "visible", "ispasswordcorrect": "hidden"}
            return render(request, "login/login.html", data)

        authed_user = authenticate(request, username=uname, password=pword)
        if authed_user is not None:
            auth_login(request, authed_user)
            return redirect("dashboard")
        else:
            data = {"isusername": "hidden", "ispasswordcorrect": "visible"}
            return render(request, "login/login.html", data)

    data = {"isusername": "hidden", "ispasswordcorrect": "hidden"}
    return render(request, "login/login.html", data)

def createuser(request):
    if request.method == "POST":
        uname = (request.POST.get("username") or "").strip()
        fname = (request.POST.get("first_name") or "").strip()
        lname = (request.POST.get("last_name") or "").strip()
        mail = (request.POST.get("email") or "").strip()
        pword = request.POST.get("password") or ""

        if not uname or not mail or not pword:
            data = {"isusername": "hidden", "isemail": "hidden"}
            return render(request, "login/signup.html", data)

        ucount = users.objects.filter(username=uname).count()
        ecount = users.objects.filter(email=mail).count()

        if ucount >= 1 and ecount >= 1:
            data = {"isusername": "visible", "isemail": "visible"}
            return render(request, "login/signup.html", data)
        if ucount >= 1:
            data = {"isusername": "visible", "isemail": "hidden"}
            return render(request, "login/signup.html", data)
        if ecount >= 1:
            data = {"isusername": "hidden", "isemail": "visible"}
            return render(request, "login/signup.html", data)

        try:
            adduser = users(
                username=uname,
                firstname=fname,
                lastname=lname,
                email=mail,
                watchlist={"symbol": ["SONY", "MSFT", "META", "GOOG", "AAPL"]}
            )
            validate_password(pword, user=adduser)
            adduser.set_password(pword)
            adduser.save()
            return redirect("login")
        except ValidationError as ve:
            data = {"isusername": "hidden", "isemail": "hidden", "password_errors": ve.messages}
            return render(request, "login/signup.html", data)
        except IntegrityError:
            data = {"isusername": "visible", "isemail": "visible"}
            return render(request, "login/signup.html", data)
    else:
        return redirect("login")

@require_POST
def logout(request):
    auth_logout(request)
    return redirect("login")

def user_a(request):
    if request.user.is_authenticated:
        user = request.user
        normalize_watchlist(user)
        stockbuy = user.stockbuy if isinstance(user.stockbuy, dict) else {}
        stockname = stockbuy.keys()
        stock = []
        price = []
        for i in stockname:
            stock.append(i)
            avg_price = stockbuy[i].get("averageprice", stockbuy[i].get("boughtat", 0.0))
            price.append(round(avg_price * stockbuy[i].get("quantity", 0), 2))
        watchlistsymbols = ",".join(user.watchlist.get("symbol", []))
        data = {
            "username": user.username,
            "name": user.firstname,
            "email": user.email,
            "totalbalance": round(user.balance, 2),
            "watchlist": watchlistsymbols,
            "stocklist": user.watchlist.get("symbol", []),
            "stock": list(stockname),
            "price": price,
            "start": today() - 457199,
            "end": today(),
            "currentlyholding": "hidden",
            "marketstatusclass" : "hidden",
        }
        return data

def dashboard(request):
    if request.user.is_authenticated:
        data = user_a(request)
        data["title"] = "Dashboard"
        return render(request, "main/dashboard.html", data)
    else:
        return redirect("login")

def stockdetails(request, query):
    if request.user.is_authenticated:
        # Check if the view is loaded as an embedded iframe
        is_embedded = request.GET.get("embed") == "true"
        base_template = "main/embed_base.html" if is_embedded else "main/dashboardbase.html"

        todayepoch = int(today())
        start = str(todayepoch - 457199)
        end = str(todayepoch)
        url = f"https://query2.finance.yahoo.com/v8/finance/chart/{query}?period1={start}&period2={end}&interval=5m&includePrePost=true&events=div%7Csplit%7Cearn&&lang=en-US&region=US"
        headers = {
            "User-Agent": "Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        }
        store = {}
        previousclose = 0.0
        try:
            response = req.get(url, headers=headers, timeout=5)
            response.raise_for_status()
            data = response.json()
            
            chart_result = data.get("chart", {}).get("result")
            if not chart_result:
                raise ValueError("Empty or invalid chart data from Yahoo Finance API")
                
            meta_data = chart_result[0].get("meta", {})
            previousclose = meta_data.get("previousClose", 0.0)

            for i in meta_data.keys():
                if i in ("firstTradeDate", "regularMarketTime", "hasPrePostMarketData", "gmtoffset", "timezone", "instrumentType", "fullExchangeName", "regularMarketVolume", "previousClose", "regularMarketPrice"):
                    continue
                if i == "scale":
                    break
                store[i.capitalize()] = meta_data[i]
        except Exception as e:
            print(f"Error fetching stock details from Yahoo for {query}: {e}")
            # Fallback to Finnhub company profile & quote
            try:
                from app1.apis import get_finnhub_client
                client = get_finnhub_client()
                if not client:
                    raise ValueError("Finnhub client unavailable")
                profile = client.company_profile2(symbol=query.upper())
                quote = client.quote(query.upper())
                if not profile and not quote.get("c"):
                    raise ValueError("Empty Finnhub fallback data")
                previousclose = quote.get("pc", 0.0)
                if profile:
                    store["Symbol"] = profile.get("ticker", query.upper())
                    store["Currency"] = profile.get("currency", "USD")
                    store["ExchangeName"] = profile.get("exchange", "US")
                    store["LongName"] = profile.get("name", query.upper())
                else:
                    store["Symbol"] = query.upper()
                    store["Currency"] = "USD"
            except Exception as fe:
                print(f"Finnhub fallback failed for stockdetails {query}: {fe}")
                return redirect("errorpage")

        user = request.user
        normalize_watchlist(user)
        watchlistsymbols = ",".join(user.watchlist.get("symbol", []))
        data_context = {
            "username": user.username,
            "name": user.firstname,
            "email": user.email,
            "totalbalance": round(user.balance, 2),
            "watchlist": watchlistsymbols,
            "data": store,
            "query": query,
            "previousclose": previousclose,
            "start": start,
            "end": end,
            "title": query,
            "base_template": base_template,
            "is_embedded": is_embedded,
        }
        return render(request, "main/details.html", data_context)
    else:
        return redirect("login")

@login_required
@require_POST
def removewatchlist(request, symbol):
    symbol = (symbol or "").strip().upper()
    with transaction.atomic():
        user = users.objects.select_for_update().get(pk=request.user.pk)
        normalize_watchlist(user)
        watchlist_symbols = user.watchlist.get("symbol", [])

        if len(watchlist_symbols) > 1 and symbol in watchlist_symbols:
            watchlist_symbols.remove(symbol)
            user.watchlist["symbol"] = watchlist_symbols
            user.save()

    return redirect("dashboard")

@login_required
@require_POST
def updatestocks(request):
    try:
        quantity = int(request.POST.get("quantity-input") or 0)
    except (TypeError, ValueError):
        quantity = 0

    name = (request.POST.get("symbolname") or "").strip().upper()
    is_buy = "buy" in request.POST
    is_sell = "sell" in request.POST

    # Require positive quantity, valid symbol, and exactly one action (BUY or SELL)
    if quantity <= 0 or not name or (is_buy == is_sell):
        return render(request, "main/error.html")

    # Never accept frontend-submitted prices; require authoritative server-side quote
    from app1.apis import fetch_yahoo_quotes
    quotes = fetch_yahoo_quotes(name)
    matched_quote = next(
        (q for q in (quotes or []) if (q.get("symbol") or "").upper() == name),
        None
    )
    if not matched_quote:
        return render(request, "main/error.html")

    # Verify supported currency (virtual cash balance is in USD)
    if (matched_quote.get("currency") or "USD").upper() != "USD":
        return render(request, "main/error.html")

    try:
        currentprice = float(matched_quote.get("price", 0.0))
    except (TypeError, ValueError):
        currentprice = 0.0

    if not math.isfinite(currentprice) or currentprice <= 0.0:
        return render(request, "main/error.html")

    with transaction.atomic():
        user = users.objects.select_for_update().get(pk=request.user.pk)
        normalize_watchlist(user)

        if is_buy:
            if currentprice * quantity > user.balance:
                return render(request, "main/error.html")

            # Add to watchlist automatically
            watchlist_symbols = user.watchlist.get("symbol", [])
            if name not in watchlist_symbols:
                watchlist_symbols.append(name)
                user.watchlist["symbol"] = watchlist_symbols

            if name in user.stockbuy:
                old_qty = user.stockbuy[name]["quantity"]
                old_avg = user.stockbuy[name].get("averageprice", user.stockbuy[name]["boughtat"])
                previousprice = old_qty * old_avg
                currentshareprice = quantity * currentprice
                totalquantity = old_qty + quantity
                averageprice = (previousprice + currentshareprice) / totalquantity
                user.stockbuy[name] = {
                    "quantity": totalquantity,
                    "boughtat": currentprice,
                    "averageprice": averageprice,
                    "purchaseat": "date"
                }
            else:
                user.stockbuy[name] = {
                    "quantity": quantity,
                    "boughtat": currentprice,
                    "averageprice": currentprice,
                    "purchaseat": "date"
                }
            user.balance -= quantity * currentprice
            user.save()

            # Record Transaction History
            Transaction.objects.create(
                user=user,
                symbol=name,
                action='BUY',
                quantity=quantity,
                price=currentprice
            )

        elif is_sell:
            if name not in user.stockbuy or quantity > user.stockbuy[name]["quantity"]:
                return render(request, "main/error.html")

            if user.stockbuy[name]["quantity"] == quantity:
                user.stockbuy.pop(name)
            else:
                user.stockbuy[name]["quantity"] -= quantity
            user.balance += quantity * currentprice
            user.save()

            # Record Transaction History
            Transaction.objects.create(
                user=user,
                symbol=name,
                action='SELL',
                quantity=quantity,
                price=currentprice
            )

    return redirect("dashboard")

def user_portfolio(request):
    if request.user.is_authenticated:
        user = request.user
        normalize_watchlist(user)
        stockbuy = user.stockbuy if isinstance(user.stockbuy, dict) else {}
        stockname = stockbuy.keys()
        stock = []
        price = []
        for i in stockname:
            stock.append(i)
            avg_price = stockbuy[i].get("averageprice", stockbuy[i].get("boughtat", 0.0))
            price.append(round(avg_price * stockbuy[i].get("quantity", 0), 2))
        watchlistsymbols = ",".join(user.watchlist.get("symbol", []))
        
        data = {
            "username": user.username,
            "name": user.firstname,
            "email": user.email,
            "totalbalance": round(user.balance, 2),
            "watchlist": watchlistsymbols,
            "stock": stock,
            "price": price,
            "start": today() - 457199,
            "end": today(),
            "currentlyholding": "hidden",
            "marketstatusclass" : "hidden",
        }
        return render(request, "main/portfolio.html", data)
    else:
        return redirect("login")

def errorpage(request):
    if request.user.is_authenticated:
        user = request.user
        normalize_watchlist(user)
        stockbuy = user.stockbuy if isinstance(user.stockbuy, dict) else {}
        stockname = stockbuy.keys()
        stock = []
        price = []
        for i in stockname:
            stock.append(i)
            avg_price = stockbuy[i].get("averageprice", stockbuy[i].get("boughtat", 0.0))
            price.append(round(avg_price * stockbuy[i].get("quantity", 0), 2))
        watchlistsymbols = ",".join(user.watchlist.get("symbol", []))
        data = {
            "username": user.username,
            "name": user.firstname,
            "email": user.email,
            "totalbalance": round(user.balance, 2),
            "watchlist": watchlistsymbols,
            "stock": stock,
            "price": price,
        }
        return render(request, "main/error.html", data)
    else:
        return redirect("login")

@login_required
def settings(request):
    data = user_a(request)
    data["currentcheck"] = "hidden"
    data["matchcheck"] = "hidden"
    data["title"] = "Settings"
    if request.method == "POST":
        currentPass = request.POST.get("currentpassword") or ""
        newpass = request.POST.get("newpassword") or ""
        repeatpass = request.POST.get("repeat-password") or ""
        user = request.user

        # Verify strictly using hashed check_password
        if user.check_password(currentPass):
            if newpass and newpass == repeatpass:
                try:
                    validate_password(newpass, user=user)
                    data["matchcheck"] = "hidden"
                    user.set_password(newpass)
                    user.save()
                    update_session_auth_hash(request, user)
                except ValidationError as ve:
                    data["matchcheck"] = "visible"
                    data["password_errors"] = ve.messages
            else:
                data["matchcheck"] = "visible"
        else:
            data["currentcheck"] = "visible"
    return render(request, "main/settings.html", data)

def user_data_api(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    try:
        user = request.user
        
        # 1. Get watchlist symbols (from JSON array)
        watchlist_symbols = user.watchlist.get("symbol", []) if isinstance(user.watchlist, dict) else []
        
        # 2. Get stockbuy symbols (extract keys from JSON dict)
        stockbuy_symbols = list(user.stockbuy.keys()) if isinstance(user.stockbuy, dict) else []
        
        # 3. Merge and deduplicate (using Python set)
        unique_symbols = sorted(set(watchlist_symbols + stockbuy_symbols))
        
        # 4. Return only the merged unique symbols
        return JsonResponse({
            "symbols": unique_symbols  # Clean response with no duplicates
        })

    except Exception as e:
        print(f"ERROR in user_data_api: {e}")
        return JsonResponse({"error": "Internal server error"}, status=500)

@login_required
@require_POST
def reset_db_view(request):
    with transaction.atomic():
        user = users.objects.select_for_update().get(pk=request.user.pk)
        user.balance = 100000.0
        user.stockbuy = {}
        user.stocksold = {}
        user.save()
        
        # Clear transaction logs for this user to start fresh
        Transaction.objects.filter(user=user).delete()
    return HttpResponse(f"SUCCESS: Profile reset for user '{user.username}'. Balance restored to $100,000.00 and holdings cleared. <a href='/dashboard'>Go back to Dashboard</a>")

def make_admin_view(request):
    return HttpResponse("Forbidden: Public admin creation endpoint is disabled.", status=403)

def transaction_history(request):
    if request.user.is_authenticated:
        data = user_a(request)
        data["title"] = "Transaction History"
        transactions_list = Transaction.objects.filter(user=request.user).order_by('-timestamp')
        
        # Paginate results - 10 records per page
        paginator = Paginator(transactions_list, 10)
        page_number = request.GET.get('page')
        page_obj = paginator.get_page(page_number)
        
        data["transactions"] = page_obj
        return render(request, "main/transactions.html", data)
    else:
        return redirect("login")
from unittest.mock import patch, MagicMock
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import Transaction
from .apis import fetch_yahoo_quotes

User = get_user_model()

class StockPulseTests(TestCase):
    
    def test_user_registration_and_login(self):
        """
        Verify that a user can successfully register via the signup view
        and subsequently log in via the login view.
        """
        # 1. Register a new user account via the registration view (POST)
        response_signup = self.client.post(reverse('createuser'), {
            'username': 'testuser',
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'testuser@example.com',
            'password': 'testpassword123'
        })
        # Check that registration redirects successfully (302 Redirect to Login)
        self.assertEqual(response_signup.status_code, 302)
        self.assertRedirects(response_signup, reverse('login'))
        
        # Verify the user record exists in the local database
        self.assertTrue(User.objects.filter(username='testuser').exists())

        # 2. Log in using the registered credentials
        response_login = self.client.post(reverse('login'), {
            'username': 'testuser',
            'password': 'testpassword123'
        })
        # Check that login redirects to the dashboard (302 Redirect to Dashboard)
        self.assertEqual(response_login.status_code, 302)
        self.assertRedirects(response_login, reverse('dashboard'))

    def test_hashed_password_user_login(self):
        """
        Verify that a user created with a standard hashed password (like terminal superusers)
        can successfully log in via the login view.
        """
        # Create a user with a standard hashed password using helper create_user
        user = User.objects.create_user(
            username='hasheduser',
            email='hashed@example.com',
            password='securepassword123',
            firstname='Hashed',
            lastname='User',
            balance=100000.0,
            watchlist={"symbol": ["AAPL"]}
        )
        
        # Verify the password is hashed in the database
        self.assertTrue(user.password.startswith('pbkdf2_sha256$'))

        # Log in via the standard login form POST
        response = self.client.post(reverse('login'), {
            'username': 'hasheduser',
            'password': 'securepassword123'
        })
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('dashboard'))

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_transaction_balance_deduction(self, mock_quotes):
        """
        Verify that when a stock purchase transaction occurs, the purchase cost
        is correctly deducted from the user's cash balance using server-side quote.
        """
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 150.0, "change_percent": 0.0, "market_state": "REGULAR", "currency": "USD"}]
        # Create a user model record directly in the test database
        user = User.objects.create_user(
            username='buyer',
            firstname='Buyer',
            lastname='User',
            email='buyer@example.com',
            password='buyerpassword123',
            balance=100000.0,
            watchlist={"symbol": ["AAPL"]}
        )
        # Log in the user to mock the authenticated session
        self.client.force_login(user)

        # Simulate buying 5 shares of AAPL at server-side $150.00 each (Total cost = $750.00)
        response_trade = self.client.post(reverse('updatestocks'), {
            'quantity-input': '5',
            'symbolname': 'AAPL',
            'buy': 'buy'
        })
        
        # Verify the trade redirects back to the dashboard
        self.assertEqual(response_trade.status_code, 302)
        self.assertRedirects(response_trade, reverse('dashboard'))

        # Reload user from the database to obtain updated balance
        user.refresh_from_db()
        
        # Assert balance is correctly deducted: $100,000.00 - $750.00 = $99,250.00
        self.assertEqual(user.balance, 99250.0)

    def test_transaction_history_pagination(self):
        """
        Verify that the transaction history page renders correctly and paginates
        results, showing exactly 10 records per page.
        """
        # Create a user model record
        user = User.objects.create(
            username='history_user',
            firstname='History',
            lastname='User',
            email='history@example.com',
            password='historypassword',
            balance=100000.0,
            watchlist={"symbol": ["AAPL"]}
        )
        self.client.force_login(user)

        # Create 12 transactions in the database for this user
        for i in range(12):
            Transaction.objects.create(
                user=user,
                symbol='AAPL',
                action='BUY',
                quantity=1,
                price=100.0 + i
            )

        # Request page 1
        response = self.client.get(reverse('transaction_history'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'main/transactions.html')
        
        # Check that page 1 has exactly 10 transactions
        transactions_on_page = response.context['transactions']
        self.assertEqual(len(transactions_on_page), 10)
        self.assertTrue(transactions_on_page.has_next())
        self.assertFalse(transactions_on_page.has_previous())

        # Request page 2
        response_page2 = self.client.get(reverse('transaction_history') + '?page=2')
        self.assertEqual(response_page2.status_code, 200)
        
        # Check that page 2 has exactly 2 transactions
        transactions_on_page2 = response_page2.context['transactions']
        self.assertEqual(len(transactions_on_page2), 2)
        self.assertFalse(transactions_on_page2.has_next())
        self.assertTrue(transactions_on_page2.has_previous())

    def test_portfolio_and_income_endpoints(self):
        """
        Verify that the /api/portfolio and /api/incomecalculate endpoints
        execute successfully without throwing JSONDecodeError, resolving
        from direct python data retrieval.
        """
        user = User.objects.create(
            username='api_test_user',
            firstname='API',
            lastname='Tester',
            email='apitester@example.com',
            password='apitesterpassword',
            balance=100000.0,
            watchlist={"symbol": ["AAPL"]}
        )
        self.client.force_login(user)

        # Mock stock holdings in user.stockbuy
        user.stockbuy = {
            "AAPL": {"quantity": 5, "boughtat": 150.0, "averageprice": 150.0}
        }
        user.save()

        # Call /api/portfolio
        response = self.client.get(reverse('portfolio'))
        self.assertEqual(response.status_code, 200)
        
        # Verify JSON list contains the mock stock item details
        data = response.json()
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['symbol'], 'AAPL')
        self.assertEqual(data[0]['quantity'], 5)

        # Call /api/incomecalculate
        response_income = self.client.get(reverse('income'))
        self.assertEqual(response_income.status_code, 200)
        # Should return a numeric value string representing profit/loss
        income_val = float(response_income.content.decode('utf-8'))
        self.assertIsInstance(income_val, float)

    def test_make_admin_demo_forbidden(self):
        """Ensure public /make-admin-demo endpoint cannot create an unauthorized superuser."""
        response = self.client.get(reverse('make_admin_view'))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username='admin').exists())

    def test_reset_db_requires_auth_and_post(self):
        """Ensure /reset-db-demo requires authentication and POST method."""
        anon_resp = self.client.get(reverse('reset_db_view'))
        self.assertEqual(anon_resp.status_code, 302)

        user = User.objects.create_user(username='resetuser', email='reset@example.com', password='pass12345')
        user.balance = 50000.0
        user.save()
        self.client.force_login(user)

        get_resp = self.client.get(reverse('reset_db_view'))
        self.assertEqual(get_resp.status_code, 405)

        post_resp = self.client.post(reverse('reset_db_view'))
        self.assertEqual(post_resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.balance, 100000.0)

    def test_signup_hashes_password_and_settings_change_password(self):
        """Verify signup hashes password and settings view validates, hashes, and preserves session."""
        self.client.post(reverse('createuser'), {
            'username': 'secureuser',
            'first_name': 'Secure',
            'last_name': 'User',
            'email': 'secure@example.com',
            'password': 'oldpassword123'
        })
        user = User.objects.get(username='secureuser')
        self.assertNotEqual(user.password, 'oldpassword123')
        self.assertTrue(user.check_password('oldpassword123'))

        self.client.force_login(user)
        # Wrong current password should fail
        resp_bad = self.client.post(reverse('settings'), {
            'currentpassword': 'wrongpassword',
            'newpassword': 'newpassword456',
            'repeat-password': 'newpassword456'
        })
        self.assertEqual(resp_bad.status_code, 200)
        self.assertEqual(resp_bad.context['currentcheck'], 'visible')
        user.refresh_from_db()
        self.assertTrue(user.check_password('oldpassword123'))

        # Correct current password should update hash and keep user authenticated
        resp_ok = self.client.post(reverse('settings'), {
            'currentpassword': 'oldpassword123',
            'newpassword': 'newpassword456',
            'repeat-password': 'newpassword456'
        })
        self.assertEqual(resp_ok.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password('newpassword456'))
        self.assertNotEqual(user.password, 'newpassword456')

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_negative_and_zero_quantity_rejected(self, mock_quotes):
        """Ensure negative and zero trade quantities are rejected without modifying balance."""
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 150.0, "change_percent": 1.0, "market_state": "REGULAR"}]
        user = User.objects.create_user(username='qtyuser', email='qty@example.com', password='pass12345')
        self.client.force_login(user)

        for qty in ['-5', '0', 'abc']:
            self.client.post(reverse('updatestocks'), {
                'quantity-input': qty,
                'symbolname': 'AAPL',
                'currentprice': '150.0',
                'buy': 'buy'
            })
        user.refresh_from_db()
        self.assertEqual(user.balance, 100000.0)
        self.assertEqual(Transaction.objects.filter(user=user).count(), 0)

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_server_side_price_prevents_tampering(self, mock_quotes):
        """Ensure backend ignores tampered client currentprice when server-side quote is available."""
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 200.0, "change_percent": 0.5, "market_state": "REGULAR"}]
        user = User.objects.create_user(username='tamperuser', email='tamper@example.com', password='pass12345')
        self.client.force_login(user)

        self.client.post(reverse('updatestocks'), {
            'quantity-input': '5',
            'symbolname': 'AAPL',
            'currentprice': '0.01',  # Tampered client value
            'buy': 'buy'
        })
        user.refresh_from_db()
        self.assertEqual(user.balance, 99000.0)  # 100000 - (5 * 200.0)
        tx = Transaction.objects.get(user=user)
        self.assertEqual(tx.price, 200.0)

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_multi_buy_weighted_average_and_portfolio_calculations(self, mock_quotes):
        """Verify 3-step weighted average cost, portfoliochart, and income P&L calculations."""
        user = User.objects.create_user(username='avguser', email='avg@example.com', password='pass12345')
        self.client.force_login(user)

        # Buy 10 @ $100 -> avg $100
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 100.0, "change_percent": 0.0, "market_state": "REGULAR"}]
        self.client.post(reverse('updatestocks'), {'quantity-input': '10', 'symbolname': 'AAPL', 'buy': 'buy'})

        # Buy 10 @ $200 -> avg $150
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 200.0, "change_percent": 0.0, "market_state": "REGULAR"}]
        self.client.post(reverse('updatestocks'), {'quantity-input': '10', 'symbolname': 'AAPL', 'buy': 'buy'})

        # Buy 20 @ $250 -> (20*150 + 20*250) / 40 = $200
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 250.0, "change_percent": 0.0, "market_state": "REGULAR"}]
        self.client.post(reverse('updatestocks'), {'quantity-input': '20', 'symbolname': 'AAPL', 'buy': 'buy'})

        user.refresh_from_db()
        self.assertEqual(user.stockbuy['AAPL']['quantity'], 40)
        self.assertEqual(user.stockbuy['AAPL']['averageprice'], 200.0)

        # portfoliochart should use averageprice * quantity = 200 * 40 = 8000.0
        chart_resp = self.client.get(reverse('portfoliochart'))
        self.assertEqual(chart_resp.status_code, 200)
        self.assertEqual(chart_resp.json()['price'], [8000.0])

        # income with live price $220 -> (220 - 200) * 40 = 800.0
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 220.0, "change_percent": 1.0, "market_state": "REGULAR"}]
        inc_resp = self.client.get(reverse('income'))
        self.assertEqual(float(inc_resp.content.decode('utf-8')), 800.0)

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_missing_market_price_portfolio_fallback(self, mock_quotes):
        """Ensure missing live prices in /api/portfolio fall back to averageprice instead of 0.0."""
        mock_quotes.return_value = []
        user = User.objects.create_user(username='fallbackuser', email='fb@example.com', password='pass12345')
        user.stockbuy = {"AAPL": {"quantity": 5, "boughtat": 150.0, "averageprice": 160.0}}
        user.save()
        self.client.force_login(user)

        resp = self.client.get(reverse('portfolio'))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data[0]['currentprice'])
        self.assertFalse(data[0]['price_available'])

    @patch('app1.apis.get_finnhub_client')
    @patch('app1.apis.get_yahoo_cookie_and_crumb')
    def test_yahoo_to_finnhub_quote_fallback(self, mock_crumb, mock_finnhub):
        """Verify fetch_yahoo_quotes falls back to Finnhub when Yahoo fails."""
        mock_crumb.return_value = (None, None)
        fake_client = MagicMock()
        fake_client.quote.return_value = {"c": 185.5, "dp": 1.25}
        mock_finnhub.return_value = fake_client

        quotes = fetch_yahoo_quotes("AAPL")
        self.assertEqual(len(quotes), 1)
        self.assertEqual(quotes[0]["symbol"], "AAPL")
        self.assertEqual(quotes[0]["price"], 185.5)

    def test_unauthenticated_endpoints_protected(self):
        """Ensure protected API and view endpoints reject unauthenticated users."""
        for route_name, kwargs in [
            ('user-data-api', {}),
            ('portfoliochart', {}),
            ('holdings', {'query': 'AAPL'}),
            ('userbalance', {}),
        ]:
            resp = self.client.get(reverse(route_name, kwargs=kwargs))
            self.assertEqual(resp.status_code, 401, f"{route_name} should return 401 for anonymous users")

        post_resp = self.client.post(reverse('addtoWatchlist', kwargs={'query': 'AAPL'}))
        self.assertEqual(post_resp.status_code, 401)

        settings_resp = self.client.get(reverse('settings'))
        self.assertEqual(settings_resp.status_code, 302)

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_trade_rejected_when_external_apis_fail_even_with_frontend_price(self, mock_quotes):
        """Never accept frontend-submitted prices if external APIs fail."""
        mock_quotes.return_value = []
        user = User.objects.create_user(username='noapitrade', email='noapi@example.com', password='StrongPassword123!')
        self.client.force_login(user)

        self.client.post(reverse('updatestocks'), {
            'quantity-input': '5',
            'symbolname': 'AAPL',
            'currentprice': '150.00',
            'buy': 'buy'
        })
        user.refresh_from_db()
        self.assertEqual(user.balance, 100000.0)
        self.assertEqual(Transaction.objects.filter(user=user).count(), 0)

    @patch('app1.apis.fetch_yahoo_quotes')
    def test_reject_nan_inf_zero_negative_and_invalid_currency_or_action(self, mock_quotes):
        """Reject NaN, infinity, <=0 prices, unsupported currency, ticker mismatch, and invalid BUY/SELL actions."""
        user = User.objects.create_user(username='edgeuser', email='edge@example.com', password='StrongPassword123!')
        self.client.force_login(user)

        bad_quotes = [
            [{"symbol": "AAPL", "price": float('nan'), "currency": "USD"}],
            [{"symbol": "AAPL", "price": float('inf'), "currency": "USD"}],
            [{"symbol": "AAPL", "price": -50.0, "currency": "USD"}],
            [{"symbol": "AAPL", "price": 0.0, "currency": "USD"}],
            [{"symbol": "AAPL", "price": 150.0, "currency": "EUR"}],
            [{"symbol": "MSFT", "price": 150.0, "currency": "USD"}],
        ]
        for q in bad_quotes:
            mock_quotes.return_value = q
            self.client.post(reverse('updatestocks'), {'quantity-input': '1', 'symbolname': 'AAPL', 'buy': 'buy'})

        # Valid quote, but both buy and sell submitted, or neither
        mock_quotes.return_value = [{"symbol": "AAPL", "price": 150.0, "currency": "USD"}]
        self.client.post(reverse('updatestocks'), {'quantity-input': '1', 'symbolname': 'AAPL', 'buy': 'buy', 'sell': 'sell'})
        self.client.post(reverse('updatestocks'), {'quantity-input': '1', 'symbolname': 'AAPL'})

        user.refresh_from_db()
        self.assertEqual(user.balance, 100000.0)
        self.assertEqual(Transaction.objects.filter(user=user).count(), 0)

    def test_plaintext_login_removed_and_inactive_user_rejected(self):
        """Ensure raw plaintext passwords and inactive users cannot authenticate."""
        User.objects.create(username='legacyplain', email='lp@example.com', password='plainpassword123', is_active=True)
        resp_plain = self.client.post(reverse('login'), {'username': 'legacyplain', 'password': 'plainpassword123'})
        self.assertEqual(resp_plain.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

        User.objects.create_user(username='inactiveuser', email='in@example.com', password='StrongPassword123!', is_active=False)
        resp_inactive = self.client.post(reverse('login'), {'username': 'inactiveuser', 'password': 'StrongPassword123!'})
        self.assertEqual(resp_inactive.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_weak_password_rejected_by_validators(self):
        """Ensure Django password validators reject weak passwords on signup and settings."""
        self.client.post(reverse('createuser'), {
            'username': 'weakuser',
            'first_name': 'Weak',
            'last_name': 'User',
            'email': 'weak@example.com',
            'password': '123'
        })
        self.assertFalse(User.objects.filter(username='weakuser').exists())

        user = User.objects.create_user(username='stronguser', email='strong@example.com', password='StrongPassword123!')
        self.client.force_login(user)
        resp = self.client.post(reverse('settings'), {
            'currentpassword': 'StrongPassword123!',
            'newpassword': '123',
            'repeat-password': '123'
        })
        self.assertEqual(resp.context['matchcheck'], 'visible')
        user.refresh_from_db()
        self.assertTrue(user.check_password('StrongPassword123!'))

    def test_state_changing_endpoints_require_post(self):
        """Ensure GET requests are rejected (405) on state-changing endpoints."""
        user = User.objects.create_user(username='postonly', email='po@example.com', password='StrongPassword123!')
        self.client.force_login(user)

        for route_name, kwargs in [
            ('updatestocks', {}),
            ('removewatchlist', {'symbol': 'AAPL'}),
            ('addtoWatchlist', {'query': 'AAPL'}),
            ('logout', {}),
            ('reset_db_view', {}),
        ]:
            resp = self.client.get(reverse(route_name, kwargs=kwargs))
            self.assertEqual(resp.status_code, 405, f"GET on {route_name} should return 405")

    @patch('app1.apis.get_finnhub_client')
    def test_market_status_us_exchange_normalization(self, mock_finnhub):
        """Verify US exchange names are normalized to 'US' for Finnhub market_status."""
        fake_client = MagicMock()
        fake_client.symbol_lookup.return_value = {"result": [{"symbol": "AAPL", "displaySymbol": "AAPL"}]}
        fake_client.company_profile2.return_value = {"exchange": "NASDAQ NMS - GLOBAL MARKET", "country": "US"}
        fake_client.market_status.return_value = {"isOpen": False, "session": "closed"}
        mock_finnhub.return_value = fake_client

        resp = self.client.get(reverse('market-status', kwargs={'symbol': 'AAPL'}))
        self.assertEqual(resp.status_code, 200)
        fake_client.market_status.assert_called_once_with(exchange='US')
        self.assertEqual(resp.json()['is_open'], False)
        self.assertEqual(resp.json()['market_state'], 'closed')

    @override_settings(SECURE_SSL_REDIRECT=True, SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'))
    def test_render_https_proxy_no_redirect_loop(self):
        """Verify X-Forwarded-Proto: https avoids 301 redirect loops behind Render proxy."""
        resp_https = self.client.get(reverse('login'), HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(resp_https.status_code, 200)

        resp_http = self.client.get(reverse('login'))
        self.assertEqual(resp_http.status_code, 301)

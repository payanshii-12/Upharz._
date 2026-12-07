from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3, json, os, re, uuid, hmac
try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:
    BackgroundScheduler = None
# No paid AI API is used. Agent commands run through local Python/SQLite tools.

BASE = Path(__file__).resolve().parent
DB = BASE / 'upharz.db'
app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-secret-for-production')

PRODUCTS = [
    ('bouquet-01', 'Pastel Bloom Bouquet', 'Handmade fuzzy-wire flower bouquet in soft pastel shades.', 499, 12, 'Bouquets', '🌸'),
    ('keychain-01', 'Cute Chick Keychain', 'A tiny handmade chick charm, perfect for gifting.', 45, 30, 'Keychains', '🐥'),
    ('bookmark-01', 'Floral Bookmark', 'Lightweight handmade floral bookmark for book lovers.', 79, 18, 'Accessories', '🌷'),
    ('hairband-01', 'Fluffy Floral Hairband', 'A soft-touch floral hair accessory made by hand.', 149, 9, 'Accessories', '🎀'),
    ('magnet-01', 'Mini Flower Fridge Magnet', 'A cheerful handmade flower magnet for your space.', 99, 15, 'Accessories', '🌼'),
    ('bouquet-02', 'Sunshine Mini Bouquet', 'A compact yellow flower bouquet for little celebrations.', 299, 7, 'Bouquets', '🌻'),
]

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,name TEXT,description TEXT,price INTEGER,stock INTEGER,category TEXT,emoji TEXT);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,customer TEXT,email TEXT,phone TEXT,address TEXT,total INTEGER,status TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id TEXT,product_id TEXT,product_name TEXT,quantity INTEGER,unit_price INTEGER);
        CREATE TABLE IF NOT EXISTS agent_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,agent TEXT,action TEXT,details TEXT,status TEXT);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,message TEXT,kind TEXT,is_read INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        ''')
        count = con.execute('SELECT COUNT(*) FROM products').fetchone()[0]
        if count == 0:
            con.executemany('INSERT INTO products VALUES(?,?,?,?,?,?,?)', PRODUCTS)
        # Migrate persistent databases to the five storefront highlight categories.
        con.execute("UPDATE products SET category='Bouquets' WHERE id IN ('bouquet-01','bouquet-02')")
        con.execute("UPDATE products SET category='Keychains' WHERE id='keychain-01'")
        con.execute("UPDATE products SET category='Accessories' WHERE id IN ('bookmark-01','hairband-01','magnet-01')")
        con.execute("INSERT OR IGNORE INTO settings VALUES('low_stock_threshold','5')")

def log_action(agent, action, details, status='success'):
    with db() as con:
        con.execute('INSERT INTO agent_logs(created_at,agent,action,details,status) VALUES(?,?,?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M:%S %p'), agent, action, details, status))

def notify(message, kind='info'):
    with db() as con:
        con.execute('INSERT INTO notifications(created_at,message,kind) VALUES(?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M %p'), message, kind))

# ---------------- AUTONOMOUS AGENT TOOLKIT ----------------
# The agent chooses and executes these tools based on events and user requests.
def tool_check_inventory(items):
    with db() as con:
        result = []
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            if not p or p['stock'] < qty:
                return False, f"Insufficient stock for {p['name'] if p else pid}. Available: {p['stock'] if p else 0}."
            result.append({'id': pid, 'name': p['name'], 'qty': qty, 'available': p['stock']})
    log_action('Order Agent', 'check_inventory', json.dumps(result))
    return True, result

def tool_create_order(customer, email, phone, address, items):
    ok, result = tool_check_inventory(items)
    if not ok:
        log_action('Order Agent', 'check_inventory', result, 'blocked')
        return None, result
    order_id = 'UPH-' + uuid.uuid4().hex[:7].upper()
    total = 0
    with db() as con:
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            total += p['price'] * qty
        con.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)',
                    (order_id, customer, email, phone, address, total, 'Confirmed', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            con.execute('INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) VALUES(?,?,?,?,?)',
                        (order_id, pid, p['name'], qty, p['price']))
            con.execute('UPDATE products SET stock=stock-? WHERE id=?', (qty, pid))
    log_action('Order Agent', 'create_order', f'Created {order_id}; total ₹{total}; inventory updated')
    notify(f'Order {order_id} confirmed for {customer}. Total ₹{total}.', 'success')
    log_action('Notification Agent', 'create_notification', f'Order confirmation generated for {order_id}')
    tool_check_low_stock()
    return order_id, total

def tool_check_low_stock():
    with db() as con:
        threshold = int(con.execute("SELECT value FROM settings WHERE key='low_stock_threshold'").fetchone()[0])
        low = con.execute('SELECT name,stock FROM products WHERE stock<=?', (threshold,)).fetchall()
    if low:
        names = ', '.join(f"{p['name']} ({p['stock']} left)" for p in low)
        notify('Low stock alert: ' + names, 'warning')
        log_action('Inventory Agent', 'low_stock_scan', names)
    else:
        log_action('Inventory Agent', 'low_stock_scan', 'All products are above the low-stock threshold')
    return [dict(x) for x in low]

def tool_order_lookup(order_id):
    with db() as con:
        order = con.execute('SELECT * FROM orders WHERE id=?', (order_id.upper(),)).fetchone()
        if not order: return None
        items = con.execute('SELECT product_name,quantity,unit_price FROM order_items WHERE order_id=?', (order_id.upper(),)).fetchall()
    log_action('Customer Support Agent', 'lookup_order', f'Fetched status for {order_id.upper()}')
    return {'order': dict(order), 'items': [dict(x) for x in items]}

def tool_sales_summary():
    with db() as con:
        total = con.execute("SELECT COUNT(*) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        revenue = con.execute("SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        best = con.execute('SELECT product_name,SUM(quantity) qty FROM order_items GROUP BY product_id ORDER BY qty DESC LIMIT 1').fetchone()
        recent = con.execute('SELECT COUNT(*) FROM orders WHERE created_at>=?', ((datetime.now()-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()[0]
    data = {'orders': total, 'revenue': revenue, 'best_seller': best['product_name'] if best else 'No sales yet', 'last_24h': recent}
    log_action('Sales Agent', 'sales_report', json.dumps(data))
    return data

# ---------------- MULTI-AGENT TOOL ORCHESTRATION ----------------
# The LLM chooses tools; these Python functions execute real SQLite operations.
AGENT_TOOLS = [
 {"type":"function","function":{"name":"inventory_scan","description":"Scan live product stock and identify low-stock products.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"sales_report","description":"Get actual sales, revenue, best seller and recent order count.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"order_lookup","description":"Look up an order using its exact order ID.","parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}},
 {"type":"function","function":{"name":"product_catalog","description":"Search live product names, prices and stock.","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
 {"type":"function","function":{"name":"create_restock_alert","description":"Create an admin restock alert for products at or below threshold; does not purchase stock.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"scheduler_status","description":"Check whether the background Scheduler Agent is active and its inventory scan interval.","parameters":{"type":"object","properties":{},"required":[]}}}
]

def agent_catalog(query=''):
    with db() as con:
        rows=con.execute("SELECT id,name,description,price,stock,category FROM products WHERE name LIKE ? OR category LIKE ? OR description LIKE ?",(f'%{query}%',f'%{query}%',f'%{query}%')).fetchall()
    data=[dict(x) for x in rows]
    log_action('Catalog Agent','product_catalog',f'Query={query}; matches={len(data)}')
    return data

def execute_tool(name,args):
    if name=='inventory_scan': return {'low_stock':tool_check_low_stock(),'catalog':agent_catalog('')}
    if name=='sales_report': return tool_sales_summary()
    if name=='order_lookup':
        result=tool_order_lookup(args.get('order_id',''))
        return result or {'error':'Order not found'}
    if name=='product_catalog': return agent_catalog(args.get('query',''))
    if name=='create_restock_alert':
        low=tool_check_low_stock()
        if low:
            summary=', '.join(f"{x['name']} ({x['stock']} left)" for x in low)
            notify('Restock task: '+summary,'warning')
            log_action('Inventory Agent','create_restock_alert',summary)
        return {'created':bool(low),'items':low}
    if name=='scheduler_status':
        active=bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        return {'active':active,'scan_interval_hours':max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                'task':'automatic low-stock inventory monitoring'}
    return {'error':'Unknown tool'}

def run_agent(message, is_owner=False):
    """
    Free, rule-based UPHARZ agent.
    This version uses the existing SQLite tools only and never calls a paid LLM API.
    Admin-only business information is available only to an authenticated owner.
    """
    text = (message or '').strip()
    low = text.lower()

    if not text:
        return {'reply': 'Please enter a message.', 'mode': 'free_rule_based', 'tools': []}

    # Order lookup: expose only status and total, not customer contact/address.
    match = re.search(r'(uph-[a-z0-9]+)', low)
    if match or any(x in low for x in ['track order', 'order status', 'where is my order']):
        if not match:
            return {
                'reply': 'Please enter your order ID (for example, UPH-123ABCD) so I can check its status.',
                'mode': 'free_rule_based', 'tools': []
            }
        order_id = match.group(1).upper()
        data = tool_order_lookup(order_id)
        if not data:
            reply = 'I could not find that order ID. Please check it and try again.'
            tools = []
        else:
            order = data['order']
            reply = f"Order {order_id} is currently {order['status']}. Order total: ₹{order['total']}."
            tools = [{'tool': 'order_lookup', 'result': {
                'order_id': order_id, 'status': order['status'], 'total': order['total']
            }}]
        return {'reply': reply, 'mode': 'free_rule_based', 'tools': tools}

    # Product search/catalogue is safe for both customers and the owner.
    product_terms = ['product', 'price', 'catalogue', 'catalog', 'bouquet',
                     'keychain', 'bookmark', 'hairband', 'magnet', 'show me',
                     'search', 'available items']
    if any(term in low for term in product_terms):
        query = ''
        for prefix in ['search for', 'search', 'find', 'show me', 'show']:
            if low.startswith(prefix + ' '):
                query = text[len(prefix):].strip()
                break
        # Generic catalogue requests should list everything.
        if any(x in low for x in ['all products', 'all items', 'catalogue', 'catalog', 'show products']):
            query = ''
        items = agent_catalog(query)
        if items:
            lines = [f"{x['name']} — ₹{x['price']} ({x['stock']} in stock)" for x in items]
            reply = 'Here are the matching UPHARZ products: ' + '; '.join(lines)
        else:
            reply = 'I could not find a matching product. Try a product name or category such as bouquet, keychain or accessories.'
        return {'reply': reply, 'mode': 'free_rule_based',
                'tools': [{'tool': 'product_catalog', 'result': items}]}

    # The following operational tools are private to the authenticated owner.
    admin_intents = {
        'sales': ['sales', 'revenue', 'report', 'best selling', 'best seller'],
        'restock_alert': ['create restock alert', 'restock alert', 'notify me about low stock'],
        'inventory': ['stock', 'inventory', 'low stock', 'restock'],
        'scheduler': ['scheduler', 'schedule', 'automatic scan', 'background task']
    }
    requested_admin_task = next(
        (name for name, words in admin_intents.items() if any(word in low for word in words)),
        None
    )

    if requested_admin_task and not is_owner:
        return {
            'reply': 'This is an owner-only store operation. Please sign in to the UPHARZ Admin Panel to access sales, inventory and scheduler reports.',
            'mode': 'free_rule_based', 'tools': []
        }

    if requested_admin_task == 'sales':
        d = tool_sales_summary()
        reply = (f"Sales report: {d['orders']} orders, ₹{d['revenue']} total revenue, "
                 f"{d['last_24h']} orders in the last 24 hours. Best seller: {d['best_seller']}.")
        result = d
    elif requested_admin_task == 'inventory':
        items = tool_check_low_stock()
        reply = 'Inventory scan complete. Low-stock products: ' + (
            ', '.join(f"{x['name']} ({x['stock']} left)" for x in items) if items else 'none'
        ) + '.'
        result = items
    elif requested_admin_task == 'scheduler':
        active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS', '6')))
        reply = f"Scheduler Agent is {'active' if active else 'inactive'}. Inventory scans are configured every {hours} hours."
        result = {'active': active, 'scan_interval_hours': hours}
    elif requested_admin_task == 'restock_alert':
        items = tool_check_low_stock()
        if items:
            summary = ', '.join(f"{x['name']} ({x['stock']} left)" for x in items)
            notify('Restock task: ' + summary, 'warning')
            log_action('Inventory Agent', 'create_restock_alert', summary)
            reply = 'Restock alert created for: ' + summary + '.'
        else:
            reply = 'No products are currently below the low-stock threshold, so no restock alert was needed.'
        result = {'created': bool(items), 'items': items}
    else:
        reply = ('I can help with product search and order tracking. '
                 'As the store owner, you can also ask me for a sales report, low-stock scan, '
                 'restock alert or scheduler status.')
        result = None

    log_action('Free Commerce Agent', 'handled_request', low[:200])
    return {'reply': reply, 'mode': 'free_rule_based',
            'tools': ([{'tool': requested_admin_task, 'result': result}] if result is not None else [])}


@app.context_processor
def inject_globals():
    with db() as con: count = con.execute('SELECT COUNT(*) FROM notifications WHERE is_read=0').fetchone()[0]
    return {'cart_count': sum(session.get('cart', {}).values()), 'notification_count': count}

@app.route('/')
def home():
    with db() as con: products = con.execute('SELECT * FROM products ORDER BY category,name').fetchall()
    collections = [
        {'name':'Bouquets','image':'sunflower-bouquet.jpg'},
        {'name':'Keychains','image':'chick-keychain.png'},
        {'name':'Pots','image':'teddy-bouquet.png'},
        {'name':'Cartoons','image':'character-keychain.png'},
        {'name':'Accessories','image':'floral-hairband.png'},
    ]
    return render_template('home.html', products=products, collections=collections,
        testimonial_images=['customer-story-01.png', 'customer-story-02.png', 'customer-story-03.png', 'customer-story-04.png', 'customer-story-05.png', 'customer-story-06.png', 'customer-story-07.png', 'customer-story-08.png', 'customer-story-09.png', 'customer-story-10.png', 'customer-story-11.png', 'customer-story-12.png', 'customer-story-13.png', 'customer-story-14.png', 'customer-story-15.png', 'customer-story-16.png', 'customer-story-17.png', 'customer-story-18.png', 'customer-story-19.png'])

@app.route('/product/<pid>')
def product(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error'); return redirect(url_for('home'))
    return render_template('product.html', p=p)

@app.post('/cart/add/<pid>')
def add_cart(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error')
    else:
        cart = session.get('cart', {}); cart[pid] = cart.get(pid, 0) + int(request.form.get('quantity', 1)); session['cart'] = cart
        flash(f"{p['name']} added to your cart.", 'success')
    return redirect(request.referrer or url_for('home'))

@app.route('/cart')
def cart():
    cart_data=[]; total=0
    with db() as con:
        for pid, qty in session.get('cart', {}).items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p:
                line=p['price']*qty; total+=line; cart_data.append({'product':p,'qty':qty,'line':line})
    return render_template('cart.html', cart=cart_data, total=total)

@app.post('/cart/remove/<pid>')
def remove_cart(pid):
    c=session.get('cart',{}); c.pop(pid,None); session['cart']=c; return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET','POST'])
def checkout():
    cart_items=session.get('cart',{})
    if not cart_items: return redirect(url_for('home'))
    if request.method=='POST':
        oid, result = tool_create_order(request.form['customer'],request.form['email'],request.form['phone'],request.form['address'],[(k,int(v)) for k,v in cart_items.items()])
        if not oid: flash(str(result),'error'); return redirect(url_for('cart'))
        session['cart']={}; return redirect(url_for('order_success', oid=oid))
    cart_data=[]; total=0
    with db() as con:
        for pid,qty in cart_items.items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p: total+=p['price']*qty; cart_data.append({'product':p,'qty':qty})
    return render_template('checkout.html',cart=cart_data,total=total)

@app.route('/order-success/<oid>')
def order_success(oid):
    data=tool_order_lookup(oid)
    if not data: return redirect(url_for('home'))
    return render_template('order_success.html',data=data)

@app.route('/track', methods=['GET','POST'])
def track():
    data=None
    if request.method=='POST': data=tool_order_lookup(request.form['order_id'])
    return render_template('track.html',data=data)



# ---------------- PRIVATE OWNER ACCESS ----------------
# Existing admin dashboard and management handlers are retained.
# Set ADMIN_USERNAME and ADMIN_PASSWORD in the deployment environment.
@app.before_request
def protect_owner_routes():
    if request.path == '/admin' or request.path.startswith('/admin/'):
        if not session.get('upharz_owner_authenticated'):
            return redirect(url_for('owner_login', next=request.path))

@app.route('/owner-login', methods=['GET', 'POST'])
def owner_login():
    if session.get('upharz_owner_authenticated'):
        return redirect(url_for('admin'))
    if request.method == 'POST':
        configured_username = os.getenv('ADMIN_USERNAME', '')
        configured_password = os.getenv('ADMIN_PASSWORD', '')
        username = request.form.get('username', '')
        password = request.form.get('password', '')
        if not configured_username or not configured_password:
            flash('Owner login is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD in Render environment variables.', 'error')
        elif hmac.compare_digest(username, configured_username) and hmac.compare_digest(password, configured_password):
            session['upharz_owner_authenticated'] = True
            flash('Welcome to your UPHARZ owner dashboard.', 'success')
            next_url = request.args.get('next', '')
            if next_url.startswith('/admin'):
                return redirect(next_url)
            return redirect(url_for('admin'))
        else:
            flash('Invalid owner username or password.', 'error')
    return render_template('owner_login.html')

@app.route('/owner-logout', methods=['POST'])
def owner_logout():
    session.pop('upharz_owner_authenticated', None)
    flash('You have been logged out of the owner dashboard.', 'success')
    return redirect(url_for('home'))

@app.route('/admin')
def admin():
    with db() as con:
        products=con.execute('SELECT * FROM products ORDER BY stock ASC').fetchall()
        orders=con.execute('SELECT * FROM orders ORDER BY created_at DESC LIMIT 12').fetchall()
        logs=con.execute('SELECT * FROM agent_logs ORDER BY id DESC LIMIT 12').fetchall()
        notifications=con.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 8').fetchall()
        stats=tool_sales_summary()
    scheduler_active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
    scan_hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS','6')))
    return render_template('admin.html',products=products,orders=orders,logs=logs,notifications=notifications,
                           stats=stats,scheduler_active=scheduler_active,scan_hours=scan_hours)

@app.post('/admin/stock/<pid>')
def update_stock(pid):
    qty=max(0,int(request.form.get('stock',0)))
    with db() as con: con.execute('UPDATE products SET stock=? WHERE id=?',(qty,pid))
    log_action('Admin', 'manual_stock_update', f'{pid} stock set to {qty}')
    flash('Stock updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/order-status/<oid>')
def update_order(oid):
    status=request.form.get('status','Confirmed')
    if status not in ['Confirmed','Packed','Shipped','Delivered','Cancelled']: status='Confirmed'
    with db() as con: con.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
    notify(f'Order {oid} status updated to {status}.','info')
    log_action('Order Agent','update_order_status',f'{oid} → {status}')
    flash('Order status updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/scan-stock')
def scan_stock():
    tool_check_low_stock(); flash('Inventory scan completed by Inventory Agent.','success'); return redirect(url_for('admin'))

@app.post('/admin/read-notifications')
def read_notifications():
    with db() as con: con.execute('UPDATE notifications SET is_read=1')
    return redirect(url_for('admin'))

@app.route('/agent')
def agent_page(): return render_template('agent.html')

@app.post('/api/agent')
def agent_api():
    payload = request.get_json(silent=True) or {}
    message = str(payload.get('message', '')).strip()
    if not message:
        return jsonify({'reply': 'Please enter a message.'}), 400
    if len(message) > 1000:
        return jsonify({'reply': 'Please keep your message under 1000 characters.'}), 400
    is_owner = bool(session.get('upharz_owner_authenticated'))
    result = run_agent(message, is_owner=is_owner)
    return jsonify(result)

@app.route('/about')
def about(): return render_template('about.html')

def scheduled_inventory_scan():
    try:
        tool_check_low_stock()
        log_action('Scheduler Agent','scheduled_inventory_scan','Recurring autonomous stock scan completed')
    except Exception as exc:
        log_action('Scheduler Agent','scheduled_inventory_scan_error',str(exc),'error')

def start_scheduler():
    if BackgroundScheduler and os.getenv('DISABLE_SCHEDULER','0')!='1':
        scheduler=BackgroundScheduler(daemon=True)
        scheduler.add_job(scheduled_inventory_scan,'interval',hours=max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                          id='inventory_scan',replace_existing=True,max_instances=1,coalesce=True)
        scheduler.start()
        log_action('Scheduler Agent','scheduler_started',
                   f"Automatic inventory monitoring every {max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6')))} hours")
        return scheduler
    return None

init_db()
scheduler=start_scheduler()

if __name__ == '__main__':
    app.run(debug=True, port=int(os.getenv('PORT',5000)))
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3, json, os, re, uuid, hmac
try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:
    BackgroundScheduler = None
# No paid AI API is used. Agent commands run through local Python/SQLite tools.

BASE = Path(__file__).resolve().parent
DB = BASE / 'upharz.db'
app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-secret-for-production')

PRODUCTS = [
    ('bouquet-01', 'Pastel Bloom Bouquet', 'Handmade fuzzy-wire flower bouquet in soft pastel shades.', 499, 12, 'Bouquets', '🌸'),
    ('keychain-01', 'Cute Chick Keychain', 'A tiny handmade chick charm, perfect for gifting.', 45, 30, 'Keychains', '🐥'),
    ('bookmark-01', 'Floral Bookmark', 'Lightweight handmade floral bookmark for book lovers.', 79, 18, 'Accessories', '🌷'),
    ('hairband-01', 'Fluffy Floral Hairband', 'A soft-touch floral hair accessory made by hand.', 149, 9, 'Accessories', '🎀'),
    ('magnet-01', 'Mini Flower Fridge Magnet', 'A cheerful handmade flower magnet for your space.', 99, 15, 'Accessories', '🌼'),
    ('bouquet-02', 'Sunshine Mini Bouquet', 'A compact yellow flower bouquet for little celebrations.', 299, 7, 'Bouquets', '🌻'),
]

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,name TEXT,description TEXT,price INTEGER,stock INTEGER,category TEXT,emoji TEXT);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,customer TEXT,email TEXT,phone TEXT,address TEXT,total INTEGER,status TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id TEXT,product_id TEXT,product_name TEXT,quantity INTEGER,unit_price INTEGER);
        CREATE TABLE IF NOT EXISTS agent_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,agent TEXT,action TEXT,details TEXT,status TEXT);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,message TEXT,kind TEXT,is_read INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        ''')
        count = con.execute('SELECT COUNT(*) FROM products').fetchone()[0]
        if count == 0:
            con.executemany('INSERT INTO products VALUES(?,?,?,?,?,?,?)', PRODUCTS)
        # Migrate persistent databases to the five storefront highlight categories.
        con.execute("UPDATE products SET category='Bouquets' WHERE id IN ('bouquet-01','bouquet-02')")
        con.execute("UPDATE products SET category='Keychains' WHERE id='keychain-01'")
        con.execute("UPDATE products SET category='Accessories' WHERE id IN ('bookmark-01','hairband-01','magnet-01')")
        con.execute("INSERT OR IGNORE INTO settings VALUES('low_stock_threshold','5')")

def log_action(agent, action, details, status='success'):
    with db() as con:
        con.execute('INSERT INTO agent_logs(created_at,agent,action,details,status) VALUES(?,?,?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M:%S %p'), agent, action, details, status))

def notify(message, kind='info'):
    with db() as con:
        con.execute('INSERT INTO notifications(created_at,message,kind) VALUES(?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M %p'), message, kind))

# ---------------- AUTONOMOUS AGENT TOOLKIT ----------------
# The agent chooses and executes these tools based on events and user requests.
def tool_check_inventory(items):
    with db() as con:
        result = []
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            if not p or p['stock'] < qty:
                return False, f"Insufficient stock for {p['name'] if p else pid}. Available: {p['stock'] if p else 0}."
            result.append({'id': pid, 'name': p['name'], 'qty': qty, 'available': p['stock']})
    log_action('Order Agent', 'check_inventory', json.dumps(result))
    return True, result

def tool_create_order(customer, email, phone, address, items):
    ok, result = tool_check_inventory(items)
    if not ok:
        log_action('Order Agent', 'check_inventory', result, 'blocked')
        return None, result
    order_id = 'UPH-' + uuid.uuid4().hex[:7].upper()
    total = 0
    with db() as con:
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            total += p['price'] * qty
        con.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)',
                    (order_id, customer, email, phone, address, total, 'Confirmed', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            con.execute('INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) VALUES(?,?,?,?,?)',
                        (order_id, pid, p['name'], qty, p['price']))
            con.execute('UPDATE products SET stock=stock-? WHERE id=?', (qty, pid))
    log_action('Order Agent', 'create_order', f'Created {order_id}; total ₹{total}; inventory updated')
    notify(f'Order {order_id} confirmed for {customer}. Total ₹{total}.', 'success')
    log_action('Notification Agent', 'create_notification', f'Order confirmation generated for {order_id}')
    tool_check_low_stock()
    return order_id, total

def tool_check_low_stock():
    with db() as con:
        threshold = int(con.execute("SELECT value FROM settings WHERE key='low_stock_threshold'").fetchone()[0])
        low = con.execute('SELECT name,stock FROM products WHERE stock<=?', (threshold,)).fetchall()
    if low:
        names = ', '.join(f"{p['name']} ({p['stock']} left)" for p in low)
        notify('Low stock alert: ' + names, 'warning')
        log_action('Inventory Agent', 'low_stock_scan', names)
    else:
        log_action('Inventory Agent', 'low_stock_scan', 'All products are above the low-stock threshold')
    return [dict(x) for x in low]

def tool_order_lookup(order_id):
    with db() as con:
        order = con.execute('SELECT * FROM orders WHERE id=?', (order_id.upper(),)).fetchone()
        if not order: return None
        items = con.execute('SELECT product_name,quantity,unit_price FROM order_items WHERE order_id=?', (order_id.upper(),)).fetchall()
    log_action('Customer Support Agent', 'lookup_order', f'Fetched status for {order_id.upper()}')
    return {'order': dict(order), 'items': [dict(x) for x in items]}

def tool_sales_summary():
    with db() as con:
        total = con.execute("SELECT COUNT(*) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        revenue = con.execute("SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        best = con.execute('SELECT product_name,SUM(quantity) qty FROM order_items GROUP BY product_id ORDER BY qty DESC LIMIT 1').fetchone()
        recent = con.execute('SELECT COUNT(*) FROM orders WHERE created_at>=?', ((datetime.now()-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()[0]
    data = {'orders': total, 'revenue': revenue, 'best_seller': best['product_name'] if best else 'No sales yet', 'last_24h': recent}
    log_action('Sales Agent', 'sales_report', json.dumps(data))
    return data

# ---------------- MULTI-AGENT TOOL ORCHESTRATION ----------------
# The LLM chooses tools; these Python functions execute real SQLite operations.
AGENT_TOOLS = [
 {"type":"function","function":{"name":"inventory_scan","description":"Scan live product stock and identify low-stock products.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"sales_report","description":"Get actual sales, revenue, best seller and recent order count.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"order_lookup","description":"Look up an order using its exact order ID.","parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}},
 {"type":"function","function":{"name":"product_catalog","description":"Search live product names, prices and stock.","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
 {"type":"function","function":{"name":"create_restock_alert","description":"Create an admin restock alert for products at or below threshold; does not purchase stock.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"scheduler_status","description":"Check whether the background Scheduler Agent is active and its inventory scan interval.","parameters":{"type":"object","properties":{},"required":[]}}}
]

def agent_catalog(query=''):
    with db() as con:
        rows=con.execute("SELECT id,name,description,price,stock,category FROM products WHERE name LIKE ? OR category LIKE ? OR description LIKE ?",(f'%{query}%',f'%{query}%',f'%{query}%')).fetchall()
    data=[dict(x) for x in rows]
    log_action('Catalog Agent','product_catalog',f'Query={query}; matches={len(data)}')
    return data

def execute_tool(name,args):
    if name=='inventory_scan': return {'low_stock':tool_check_low_stock(),'catalog':agent_catalog('')}
    if name=='sales_report': return tool_sales_summary()
    if name=='order_lookup':
        result=tool_order_lookup(args.get('order_id',''))
        return result or {'error':'Order not found'}
    if name=='product_catalog': return agent_catalog(args.get('query',''))
    if name=='create_restock_alert':
        low=tool_check_low_stock()
        if low:
            summary=', '.join(f"{x['name']} ({x['stock']} left)" for x in low)
            notify('Restock task: '+summary,'warning')
            log_action('Inventory Agent','create_restock_alert',summary)
        return {'created':bool(low),'items':low}
    if name=='scheduler_status':
        active=bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        return {'active':active,'scan_interval_hours':max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                'task':'automatic low-stock inventory monitoring'}
    return {'error':'Unknown tool'}

def run_agent(message, is_owner=False):
    """
    Free, rule-based UPHARZ agent.
    This version uses the existing SQLite tools only and never calls a paid LLM API.
    Admin-only business information is available only to an authenticated owner.
    """
    text = (message or '').strip()
    low = text.lower()

    if not text:
        return {'reply': 'Please enter a message.', 'mode': 'free_rule_based', 'tools': []}

    # Order lookup: expose only status and total, not customer contact/address.
    match = re.search(r'(uph-[a-z0-9]+)', low)
    if match or any(x in low for x in ['track order', 'order status', 'where is my order']):
        if not match:
            return {
                'reply': 'Please enter your order ID (for example, UPH-123ABCD) so I can check its status.',
                'mode': 'free_rule_based', 'tools': []
            }
        order_id = match.group(1).upper()
        data = tool_order_lookup(order_id)
        if not data:
            reply = 'I could not find that order ID. Please check it and try again.'
            tools = []
        else:
            order = data['order']
            reply = f"Order {order_id} is currently {order['status']}. Order total: ₹{order['total']}."
            tools = [{'tool': 'order_lookup', 'result': {
                'order_id': order_id, 'status': order['status'], 'total': order['total']
            }}]
        return {'reply': reply, 'mode': 'free_rule_based', 'tools': tools}

    # Product search/catalogue is safe for both customers and the owner.
    product_terms = ['product', 'price', 'catalogue', 'catalog', 'bouquet',
                     'keychain', 'bookmark', 'hairband', 'magnet', 'show me',
                     'search', 'available items']
    if any(term in low for term in product_terms):
        query = ''
        for prefix in ['search for', 'search', 'find', 'show me', 'show']:
            if low.startswith(prefix + ' '):
                query = text[len(prefix):].strip()
                break
        # Generic catalogue requests should list everything.
        if any(x in low for x in ['all products', 'all items', 'catalogue', 'catalog', 'show products']):
            query = ''
        items = agent_catalog(query)
        if items:
            lines = [f"{x['name']} — ₹{x['price']} ({x['stock']} in stock)" for x in items]
            reply = 'Here are the matching UPHARZ products: ' + '; '.join(lines)
        else:
            reply = 'I could not find a matching product. Try a product name or category such as bouquet, keychain or accessories.'
        return {'reply': reply, 'mode': 'free_rule_based',
                'tools': [{'tool': 'product_catalog', 'result': items}]}

    # The following operational tools are private to the authenticated owner.
    admin_intents = {
        'sales': ['sales', 'revenue', 'report', 'best selling', 'best seller'],
        'restock_alert': ['create restock alert', 'restock alert', 'notify me about low stock'],
        'inventory': ['stock', 'inventory', 'low stock', 'restock'],
        'scheduler': ['scheduler', 'schedule', 'automatic scan', 'background task']
    }
    requested_admin_task = next(
        (name for name, words in admin_intents.items() if any(word in low for word in words)),
        None
    )

    if requested_admin_task and not is_owner:
        return {
            'reply': 'This is an owner-only store operation. Please sign in to the UPHARZ Admin Panel to access sales, inventory and scheduler reports.',
            'mode': 'free_rule_based', 'tools': []
        }

    if requested_admin_task == 'sales':
        d = tool_sales_summary()
        reply = (f"Sales report: {d['orders']} orders, ₹{d['revenue']} total revenue, "
                 f"{d['last_24h']} orders in the last 24 hours. Best seller: {d['best_seller']}.")
        result = d
    elif requested_admin_task == 'inventory':
        items = tool_check_low_stock()
        reply = 'Inventory scan complete. Low-stock products: ' + (
            ', '.join(f"{x['name']} ({x['stock']} left)" for x in items) if items else 'none'
        ) + '.'
        result = items
    elif requested_admin_task == 'scheduler':
        active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS', '6')))
        reply = f"Scheduler Agent is {'active' if active else 'inactive'}. Inventory scans are configured every {hours} hours."
        result = {'active': active, 'scan_interval_hours': hours}
    elif requested_admin_task == 'restock_alert':
        items = tool_check_low_stock()
        if items:
            summary = ', '.join(f"{x['name']} ({x['stock']} left)" for x in items)
            notify('Restock task: ' + summary, 'warning')
            log_action('Inventory Agent', 'create_restock_alert', summary)
            reply = 'Restock alert created for: ' + summary + '.'
        else:
            reply = 'No products are currently below the low-stock threshold, so no restock alert was needed.'
        result = {'created': bool(items), 'items': items}
    else:
        reply = ('I can help with product search and order tracking. '
                 'As the store owner, you can also ask me for a sales report, low-stock scan, '
                 'restock alert or scheduler status.')
        result = None

    log_action('Free Commerce Agent', 'handled_request', low[:200])
    return {'reply': reply, 'mode': 'free_rule_based',
            'tools': ([{'tool': requested_admin_task, 'result': result}] if result is not None else [])}


@app.context_processor
def inject_globals():
    with db() as con: count = con.execute('SELECT COUNT(*) FROM notifications WHERE is_read=0').fetchone()[0]
    return {'cart_count': sum(session.get('cart', {}).values()), 'notification_count': count}

@app.route('/')
def home():
    with db() as con: products = con.execute('SELECT * FROM products ORDER BY category,name').fetchall()
    collections = [
        {'name':'Bouquets','image':'sunflower-bouquet.jpg'},
        {'name':'Keychains','image':'chick-keychain.png'},
        {'name':'Pots','image':'teddy-bouquet.png'},
        {'name':'Cartoons','image':'character-keychain.png'},
        {'name':'Accessories','image':'floral-hairband.png'},
    ]
    return render_template('home.html', products=products, collections=collections,
        testimonial_images=['customer-story-01.png', 'customer-story-02.png', 'customer-story-03.png', 'customer-story-04.png', 'customer-story-05.png', 'customer-story-06.png', 'customer-story-07.png', 'customer-story-08.png', 'customer-story-09.png', 'customer-story-10.png', 'customer-story-11.png', 'customer-story-12.png', 'customer-story-13.png', 'customer-story-14.png', 'customer-story-15.png', 'customer-story-16.png', 'customer-story-17.png', 'customer-story-18.png', 'customer-story-19.png'])

@app.route('/product/<pid>')
def product(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error'); return redirect(url_for('home'))
    return render_template('product.html', p=p)

@app.post('/cart/add/<pid>')
def add_cart(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error')
    else:
        cart = session.get('cart', {}); cart[pid] = cart.get(pid, 0) + int(request.form.get('quantity', 1)); session['cart'] = cart
        flash(f"{p['name']} added to your cart.", 'success')
    return redirect(request.referrer or url_for('home'))

@app.route('/cart')
def cart():
    cart_data=[]; total=0
    with db() as con:
        for pid, qty in session.get('cart', {}).items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p:
                line=p['price']*qty; total+=line; cart_data.append({'product':p,'qty':qty,'line':line})
    return render_template('cart.html', cart=cart_data, total=total)

@app.post('/cart/remove/<pid>')
def remove_cart(pid):
    c=session.get('cart',{}); c.pop(pid,None); session['cart']=c; return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET','POST'])
def checkout():
    cart_items=session.get('cart',{})
    if not cart_items: return redirect(url_for('home'))
    if request.method=='POST':
        oid, result = tool_create_order(request.form['customer'],request.form['email'],request.form['phone'],request.form['address'],[(k,int(v)) for k,v in cart_items.items()])
        if not oid: flash(str(result),'error'); return redirect(url_for('cart'))
        session['cart']={}; return redirect(url_for('order_success', oid=oid))
    cart_data=[]; total=0
    with db() as con:
        for pid,qty in cart_items.items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p: total+=p['price']*qty; cart_data.append({'product':p,'qty':qty})
    return render_template('checkout.html',cart=cart_data,total=total)

@app.route('/order-success/<oid>')
def order_success(oid):
    data=tool_order_lookup(oid)
    if not data: return redirect(url_for('home'))
    return render_template('order_success.html',data=data)

@app.route('/track', methods=['GET','POST'])
def track():
    data=None
    if request.method=='POST': data=tool_order_lookup(request.form['order_id'])
    return render_template('track.html',data=data)



# ---------------- PRIVATE OWNER ACCESS ----------------
# Existing admin dashboard and management handlers are retained.
# Set ADMIN_USERNAME and ADMIN_PASSWORD in the deployment environment.
@app.before_request
def protect_owner_routes():
    if request.path == '/admin' or request.path.startswith('/admin/'):
        if not session.get('upharz_owner_authenticated'):
            return redirect(url_for('owner_login', next=request.path))

@app.route('/owner-login', methods=['GET', 'POST'])
def owner_login():
    if session.get('upharz_owner_authenticated'):
        return redirect(url_for('admin'))
    if request.method == 'POST':
        configured_username = os.getenv('ADMIN_USERNAME', '')
        configured_password = os.getenv('ADMIN_PASSWORD', '')
        username = request.form.get('username', '')
        password = request.form.get('password', '')
        if not configured_username or not configured_password:
            flash('Owner login is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD in Render environment variables.', 'error')
        elif hmac.compare_digest(username, configured_username) and hmac.compare_digest(password, configured_password):
            session['upharz_owner_authenticated'] = True
            flash('Welcome to your UPHARZ owner dashboard.', 'success')
            next_url = request.args.get('next', '')
            if next_url.startswith('/admin'):
                return redirect(next_url)
            return redirect(url_for('admin'))
        else:
            flash('Invalid owner username or password.', 'error')
    return render_template('owner_login.html')

@app.route('/owner-logout', methods=['POST'])
def owner_logout():
    session.pop('upharz_owner_authenticated', None)
    flash('You have been logged out of the owner dashboard.', 'success')
    return redirect(url_for('home'))

@app.route('/admin')
def admin():
    with db() as con:
        products=con.execute('SELECT * FROM products ORDER BY stock ASC').fetchall()
        orders=con.execute('SELECT * FROM orders ORDER BY created_at DESC LIMIT 12').fetchall()
        logs=con.execute('SELECT * FROM agent_logs ORDER BY id DESC LIMIT 12').fetchall()
        notifications=con.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 8').fetchall()
        stats=tool_sales_summary()
    scheduler_active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
    scan_hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS','6')))
    return render_template('admin.html',products=products,orders=orders,logs=logs,notifications=notifications,
                           stats=stats,scheduler_active=scheduler_active,scan_hours=scan_hours)

@app.post('/admin/stock/<pid>')
def update_stock(pid):
    qty=max(0,int(request.form.get('stock',0)))
    with db() as con: con.execute('UPDATE products SET stock=? WHERE id=?',(qty,pid))
    log_action('Admin', 'manual_stock_update', f'{pid} stock set to {qty}')
    flash('Stock updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/order-status/<oid>')
def update_order(oid):
    status=request.form.get('status','Confirmed')
    if status not in ['Confirmed','Packed','Shipped','Delivered','Cancelled']: status='Confirmed'
    with db() as con: con.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
    notify(f'Order {oid} status updated to {status}.','info')
    log_action('Order Agent','update_order_status',f'{oid} → {status}')
    flash('Order status updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/scan-stock')
def scan_stock():
    tool_check_low_stock(); flash('Inventory scan completed by Inventory Agent.','success'); return redirect(url_for('admin'))

@app.post('/admin/read-notifications')
def read_notifications():
    with db() as con: con.execute('UPDATE notifications SET is_read=1')
    return redirect(url_for('admin'))

@app.route('/agent')
def agent_page(): return render_template('agent.html')

@app.post('/api/agent')
def agent_api():
    payload = request.get_json(silent=True) or {}
    message = str(payload.get('message', '')).strip()
    if not message:
        return jsonify({'reply': 'Please enter a message.'}), 400
    if len(message) > 1000:
        return jsonify({'reply': 'Please keep your message under 1000 characters.'}), 400
    is_owner = bool(session.get('upharz_owner_authenticated'))
    result = run_agent(message, is_owner=is_owner)
    return jsonify(result)

@app.route('/about')
def about(): return render_template('about.html')

def scheduled_inventory_scan():
    try:
        tool_check_low_stock()
        log_action('Scheduler Agent','scheduled_inventory_scan','Recurring autonomous stock scan completed')
    except Exception as exc:
        log_action('Scheduler Agent','scheduled_inventory_scan_error',str(exc),'error')

def start_scheduler():
    if BackgroundScheduler and os.getenv('DISABLE_SCHEDULER','0')!='1':
        scheduler=BackgroundScheduler(daemon=True)
        scheduler.add_job(scheduled_inventory_scan,'interval',hours=max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                          id='inventory_scan',replace_existing=True,max_instances=1,coalesce=True)
        scheduler.start()
        log_action('Scheduler Agent','scheduler_started',
                   f"Automatic inventory monitoring every {max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6')))} hours")
        return scheduler
    return None

init_db()
scheduler=start_scheduler()

if __name__ == '__main__':
    app.run(debug=True, port=int(os.getenv('PORT',5000)))
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3, json, os, re, uuid, hmac
try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:
    BackgroundScheduler = None
# No paid AI API is used. Agent commands run through local Python/SQLite tools.

BASE = Path(__file__).resolve().parent
DB = BASE / 'upharz.db'
app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-secret-for-production')

PRODUCTS = [
    ('bouquet-01', 'Pastel Bloom Bouquet', 'Handmade fuzzy-wire flower bouquet in soft pastel shades.', 499, 12, 'Bouquets', '🌸'),
    ('keychain-01', 'Cute Chick Keychain', 'A tiny handmade chick charm, perfect for gifting.', 45, 30, 'Keychains', '🐥'),
    ('bookmark-01', 'Floral Bookmark', 'Lightweight handmade floral bookmark for book lovers.', 79, 18, 'Accessories', '🌷'),
    ('hairband-01', 'Fluffy Floral Hairband', 'A soft-touch floral hair accessory made by hand.', 149, 9, 'Accessories', '🎀'),
    ('magnet-01', 'Mini Flower Fridge Magnet', 'A cheerful handmade flower magnet for your space.', 99, 15, 'Accessories', '🌼'),
    ('bouquet-02', 'Sunshine Mini Bouquet', 'A compact yellow flower bouquet for little celebrations.', 299, 7, 'Bouquets', '🌻'),
]

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,name TEXT,description TEXT,price INTEGER,stock INTEGER,category TEXT,emoji TEXT);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,customer TEXT,email TEXT,phone TEXT,address TEXT,total INTEGER,status TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id TEXT,product_id TEXT,product_name TEXT,quantity INTEGER,unit_price INTEGER);
        CREATE TABLE IF NOT EXISTS agent_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,agent TEXT,action TEXT,details TEXT,status TEXT);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,message TEXT,kind TEXT,is_read INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        ''')
        count = con.execute('SELECT COUNT(*) FROM products').fetchone()[0]
        if count == 0:
            con.executemany('INSERT INTO products VALUES(?,?,?,?,?,?,?)', PRODUCTS)
        # Migrate persistent databases to the five storefront highlight categories.
        con.execute("UPDATE products SET category='Bouquets' WHERE id IN ('bouquet-01','bouquet-02')")
        con.execute("UPDATE products SET category='Keychains' WHERE id='keychain-01'")
        con.execute("UPDATE products SET category='Accessories' WHERE id IN ('bookmark-01','hairband-01','magnet-01')")
        con.execute("INSERT OR IGNORE INTO settings VALUES('low_stock_threshold','5')")

def log_action(agent, action, details, status='success'):
    with db() as con:
        con.execute('INSERT INTO agent_logs(created_at,agent,action,details,status) VALUES(?,?,?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M:%S %p'), agent, action, details, status))

def notify(message, kind='info'):
    with db() as con:
        con.execute('INSERT INTO notifications(created_at,message,kind) VALUES(?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M %p'), message, kind))

# ---------------- AUTONOMOUS AGENT TOOLKIT ----------------
# The agent chooses and executes these tools based on events and user requests.
def tool_check_inventory(items):
    with db() as con:
        result = []
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            if not p or p['stock'] < qty:
                return False, f"Insufficient stock for {p['name'] if p else pid}. Available: {p['stock'] if p else 0}."
            result.append({'id': pid, 'name': p['name'], 'qty': qty, 'available': p['stock']})
    log_action('Order Agent', 'check_inventory', json.dumps(result))
    return True, result

def tool_create_order(customer, email, phone, address, items):
    ok, result = tool_check_inventory(items)
    if not ok:
        log_action('Order Agent', 'check_inventory', result, 'blocked')
        return None, result
    order_id = 'UPH-' + uuid.uuid4().hex[:7].upper()
    total = 0
    with db() as con:
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            total += p['price'] * qty
        con.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)',
                    (order_id, customer, email, phone, address, total, 'Confirmed', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            con.execute('INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) VALUES(?,?,?,?,?)',
                        (order_id, pid, p['name'], qty, p['price']))
            con.execute('UPDATE products SET stock=stock-? WHERE id=?', (qty, pid))
    log_action('Order Agent', 'create_order', f'Created {order_id}; total ₹{total}; inventory updated')
    notify(f'Order {order_id} confirmed for {customer}. Total ₹{total}.', 'success')
    log_action('Notification Agent', 'create_notification', f'Order confirmation generated for {order_id}')
    tool_check_low_stock()
    return order_id, total

def tool_check_low_stock():
    with db() as con:
        threshold = int(con.execute("SELECT value FROM settings WHERE key='low_stock_threshold'").fetchone()[0])
        low = con.execute('SELECT name,stock FROM products WHERE stock<=?', (threshold,)).fetchall()
    if low:
        names = ', '.join(f"{p['name']} ({p['stock']} left)" for p in low)
        notify('Low stock alert: ' + names, 'warning')
        log_action('Inventory Agent', 'low_stock_scan', names)
    else:
        log_action('Inventory Agent', 'low_stock_scan', 'All products are above the low-stock threshold')
    return [dict(x) for x in low]

def tool_order_lookup(order_id):
    with db() as con:
        order = con.execute('SELECT * FROM orders WHERE id=?', (order_id.upper(),)).fetchone()
        if not order: return None
        items = con.execute('SELECT product_name,quantity,unit_price FROM order_items WHERE order_id=?', (order_id.upper(),)).fetchall()
    log_action('Customer Support Agent', 'lookup_order', f'Fetched status for {order_id.upper()}')
    return {'order': dict(order), 'items': [dict(x) for x in items]}

def tool_sales_summary():
    with db() as con:
        total = con.execute("SELECT COUNT(*) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        revenue = con.execute("SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        best = con.execute('SELECT product_name,SUM(quantity) qty FROM order_items GROUP BY product_id ORDER BY qty DESC LIMIT 1').fetchone()
        recent = con.execute('SELECT COUNT(*) FROM orders WHERE created_at>=?', ((datetime.now()-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()[0]
    data = {'orders': total, 'revenue': revenue, 'best_seller': best['product_name'] if best else 'No sales yet', 'last_24h': recent}
    log_action('Sales Agent', 'sales_report', json.dumps(data))
    return data

# ---------------- MULTI-AGENT TOOL ORCHESTRATION ----------------
# The LLM chooses tools; these Python functions execute real SQLite operations.
AGENT_TOOLS = [
 {"type":"function","function":{"name":"inventory_scan","description":"Scan live product stock and identify low-stock products.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"sales_report","description":"Get actual sales, revenue, best seller and recent order count.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"order_lookup","description":"Look up an order using its exact order ID.","parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}},
 {"type":"function","function":{"name":"product_catalog","description":"Search live product names, prices and stock.","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
 {"type":"function","function":{"name":"create_restock_alert","description":"Create an admin restock alert for products at or below threshold; does not purchase stock.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"scheduler_status","description":"Check whether the background Scheduler Agent is active and its inventory scan interval.","parameters":{"type":"object","properties":{},"required":[]}}}
]

def agent_catalog(query=''):
    with db() as con:
        rows=con.execute("SELECT id,name,description,price,stock,category FROM products WHERE name LIKE ? OR category LIKE ? OR description LIKE ?",(f'%{query}%',f'%{query}%',f'%{query}%')).fetchall()
    data=[dict(x) for x in rows]
    log_action('Catalog Agent','product_catalog',f'Query={query}; matches={len(data)}')
    return data

def execute_tool(name,args):
    if name=='inventory_scan': return {'low_stock':tool_check_low_stock(),'catalog':agent_catalog('')}
    if name=='sales_report': return tool_sales_summary()
    if name=='order_lookup':
        result=tool_order_lookup(args.get('order_id',''))
        return result or {'error':'Order not found'}
    if name=='product_catalog': return agent_catalog(args.get('query',''))
    if name=='create_restock_alert':
        low=tool_check_low_stock()
        if low:
            summary=', '.join(f"{x['name']} ({x['stock']} left)" for x in low)
            notify('Restock task: '+summary,'warning')
            log_action('Inventory Agent','create_restock_alert',summary)
        return {'created':bool(low),'items':low}
    if name=='scheduler_status':
        active=bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        return {'active':active,'scan_interval_hours':max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                'task':'automatic low-stock inventory monitoring'}
    return {'error':'Unknown tool'}

def run_agent(message, is_owner=False):
    """
    Free, rule-based UPHARZ agent.
    This version uses the existing SQLite tools only and never calls a paid LLM API.
    Admin-only business information is available only to an authenticated owner.
    """
    text = (message or '').strip()
    low = text.lower()

    if not text:
        return {'reply': 'Please enter a message.', 'mode': 'free_rule_based', 'tools': []}

    # Order lookup: expose only status and total, not customer contact/address.
    match = re.search(r'(uph-[a-z0-9]+)', low)
    if match or any(x in low for x in ['track order', 'order status', 'where is my order']):
        if not match:
            return {
                'reply': 'Please enter your order ID (for example, UPH-123ABCD) so I can check its status.',
                'mode': 'free_rule_based', 'tools': []
            }
        order_id = match.group(1).upper()
        data = tool_order_lookup(order_id)
        if not data:
            reply = 'I could not find that order ID. Please check it and try again.'
            tools = []
        else:
            order = data['order']
            reply = f"Order {order_id} is currently {order['status']}. Order total: ₹{order['total']}."
            tools = [{'tool': 'order_lookup', 'result': {
                'order_id': order_id, 'status': order['status'], 'total': order['total']
            }}]
        return {'reply': reply, 'mode': 'free_rule_based', 'tools': tools}

    # Product search/catalogue is safe for both customers and the owner.
    product_terms = ['product', 'price', 'catalogue', 'catalog', 'bouquet',
                     'keychain', 'bookmark', 'hairband', 'magnet', 'show me',
                     'search', 'available items']
    if any(term in low for term in product_terms):
        query = ''
        for prefix in ['search for', 'search', 'find', 'show me', 'show']:
            if low.startswith(prefix + ' '):
                query = text[len(prefix):].strip()
                break
        # Generic catalogue requests should list everything.
        if any(x in low for x in ['all products', 'all items', 'catalogue', 'catalog', 'show products']):
            query = ''
        items = agent_catalog(query)
        if items:
            lines = [f"{x['name']} — ₹{x['price']} ({x['stock']} in stock)" for x in items]
            reply = 'Here are the matching UPHARZ products: ' + '; '.join(lines)
        else:
            reply = 'I could not find a matching product. Try a product name or category such as bouquet, keychain or accessories.'
        return {'reply': reply, 'mode': 'free_rule_based',
                'tools': [{'tool': 'product_catalog', 'result': items}]}

    # The following operational tools are private to the authenticated owner.
    admin_intents = {
        'sales': ['sales', 'revenue', 'report', 'best selling', 'best seller'],
        'restock_alert': ['create restock alert', 'restock alert', 'notify me about low stock'],
        'inventory': ['stock', 'inventory', 'low stock', 'restock'],
        'scheduler': ['scheduler', 'schedule', 'automatic scan', 'background task']
    }
    requested_admin_task = next(
        (name for name, words in admin_intents.items() if any(word in low for word in words)),
        None
    )

    if requested_admin_task and not is_owner:
        return {
            'reply': 'This is an owner-only store operation. Please sign in to the UPHARZ Admin Panel to access sales, inventory and scheduler reports.',
            'mode': 'free_rule_based', 'tools': []
        }

    if requested_admin_task == 'sales':
        d = tool_sales_summary()
        reply = (f"Sales report: {d['orders']} orders, ₹{d['revenue']} total revenue, "
                 f"{d['last_24h']} orders in the last 24 hours. Best seller: {d['best_seller']}.")
        result = d
    elif requested_admin_task == 'inventory':
        items = tool_check_low_stock()
        reply = 'Inventory scan complete. Low-stock products: ' + (
            ', '.join(f"{x['name']} ({x['stock']} left)" for x in items) if items else 'none'
        ) + '.'
        result = items
    elif requested_admin_task == 'scheduler':
        active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS', '6')))
        reply = f"Scheduler Agent is {'active' if active else 'inactive'}. Inventory scans are configured every {hours} hours."
        result = {'active': active, 'scan_interval_hours': hours}
    elif requested_admin_task == 'restock_alert':
        items = tool_check_low_stock()
        if items:
            summary = ', '.join(f"{x['name']} ({x['stock']} left)" for x in items)
            notify('Restock task: ' + summary, 'warning')
            log_action('Inventory Agent', 'create_restock_alert', summary)
            reply = 'Restock alert created for: ' + summary + '.'
        else:
            reply = 'No products are currently below the low-stock threshold, so no restock alert was needed.'
        result = {'created': bool(items), 'items': items}
    else:
        reply = ('I can help with product search and order tracking. '
                 'As the store owner, you can also ask me for a sales report, low-stock scan, '
                 'restock alert or scheduler status.')
        result = None

    log_action('Free Commerce Agent', 'handled_request', low[:200])
    return {'reply': reply, 'mode': 'free_rule_based',
            'tools': ([{'tool': requested_admin_task, 'result': result}] if result is not None else [])}


@app.context_processor
def inject_globals():
    with db() as con: count = con.execute('SELECT COUNT(*) FROM notifications WHERE is_read=0').fetchone()[0]
    return {'cart_count': sum(session.get('cart', {}).values()), 'notification_count': count}

@app.route('/')
def home():
    with db() as con: products = con.execute('SELECT * FROM products ORDER BY category,name').fetchall()
    collections = [
        {'name':'Bouquets','image':'sunflower-bouquet.jpg'},
        {'name':'Keychains','image':'chick-keychain.png'},
        {'name':'Pots','image':'teddy-bouquet.png'},
        {'name':'Cartoons','image':'character-keychain.png'},
        {'name':'Accessories','image':'floral-hairband.png'},
    ]
    return render_template('home.html', products=products, collections=collections,
        testimonial_images=['customer-story-01.png', 'customer-story-02.png', 'customer-story-03.png', 'customer-story-04.png', 'customer-story-05.png', 'customer-story-06.png', 'customer-story-07.png', 'customer-story-08.png', 'customer-story-09.png', 'customer-story-10.png', 'customer-story-11.png', 'customer-story-12.png', 'customer-story-13.png', 'customer-story-14.png', 'customer-story-15.png', 'customer-story-16.png', 'customer-story-17.png', 'customer-story-18.png', 'customer-story-19.png'])

@app.route('/product/<pid>')
def product(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error'); return redirect(url_for('home'))
    return render_template('product.html', p=p)

@app.post('/cart/add/<pid>')
def add_cart(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error')
    else:
        cart = session.get('cart', {}); cart[pid] = cart.get(pid, 0) + int(request.form.get('quantity', 1)); session['cart'] = cart
        flash(f"{p['name']} added to your cart.", 'success')
    return redirect(request.referrer or url_for('home'))

@app.route('/cart')
def cart():
    cart_data=[]; total=0
    with db() as con:
        for pid, qty in session.get('cart', {}).items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p:
                line=p['price']*qty; total+=line; cart_data.append({'product':p,'qty':qty,'line':line})
    return render_template('cart.html', cart=cart_data, total=total)

@app.post('/cart/remove/<pid>')
def remove_cart(pid):
    c=session.get('cart',{}); c.pop(pid,None); session['cart']=c; return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET','POST'])
def checkout():
    cart_items=session.get('cart',{})
    if not cart_items: return redirect(url_for('home'))
    if request.method=='POST':
        oid, result = tool_create_order(request.form['customer'],request.form['email'],request.form['phone'],request.form['address'],[(k,int(v)) for k,v in cart_items.items()])
        if not oid: flash(str(result),'error'); return redirect(url_for('cart'))
        session['cart']={}; return redirect(url_for('order_success', oid=oid))
    cart_data=[]; total=0
    with db() as con:
        for pid,qty in cart_items.items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p: total+=p['price']*qty; cart_data.append({'product':p,'qty':qty})
    return render_template('checkout.html',cart=cart_data,total=total)

@app.route('/order-success/<oid>')
def order_success(oid):
    data=tool_order_lookup(oid)
    if not data: return redirect(url_for('home'))
    return render_template('order_success.html',data=data)

@app.route('/track', methods=['GET','POST'])
def track():
    data=None
    if request.method=='POST': data=tool_order_lookup(request.form['order_id'])
    return render_template('track.html',data=data)



# ---------------- PRIVATE OWNER ACCESS ----------------
# Existing admin dashboard and management handlers are retained.
# Set ADMIN_USERNAME and ADMIN_PASSWORD in the deployment environment.
@app.before_request
def protect_owner_routes():
    if request.path == '/admin' or request.path.startswith('/admin/'):
        if not session.get('upharz_owner_authenticated'):
            return redirect(url_for('owner_login', next=request.path))

@app.route('/owner-login', methods=['GET', 'POST'])
def owner_login():
    if session.get('upharz_owner_authenticated'):
        return redirect(url_for('admin'))
    if request.method == 'POST':
        configured_username = os.getenv('ADMIN_USERNAME', '')
        configured_password = os.getenv('ADMIN_PASSWORD', '')
        username = request.form.get('username', '')
        password = request.form.get('password', '')
        if not configured_username or not configured_password:
            flash('Owner login is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD in Render environment variables.', 'error')
        elif hmac.compare_digest(username, configured_username) and hmac.compare_digest(password, configured_password):
            session['upharz_owner_authenticated'] = True
            flash('Welcome to your UPHARZ owner dashboard.', 'success')
            next_url = request.args.get('next', '')
            if next_url.startswith('/admin'):
                return redirect(next_url)
            return redirect(url_for('admin'))
        else:
            flash('Invalid owner username or password.', 'error')
    return render_template('owner_login.html')

@app.route('/owner-logout', methods=['POST'])
def owner_logout():
    session.pop('upharz_owner_authenticated', None)
    flash('You have been logged out of the owner dashboard.', 'success')
    return redirect(url_for('home'))

@app.route('/admin')
def admin():
    with db() as con:
        products=con.execute('SELECT * FROM products ORDER BY stock ASC').fetchall()
        orders=con.execute('SELECT * FROM orders ORDER BY created_at DESC LIMIT 12').fetchall()
        logs=con.execute('SELECT * FROM agent_logs ORDER BY id DESC LIMIT 12').fetchall()
        notifications=con.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 8').fetchall()
        stats=tool_sales_summary()
    scheduler_active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
    scan_hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS','6')))
    return render_template('admin.html',products=products,orders=orders,logs=logs,notifications=notifications,
                           stats=stats,scheduler_active=scheduler_active,scan_hours=scan_hours)

@app.post('/admin/stock/<pid>')
def update_stock(pid):
    qty=max(0,int(request.form.get('stock',0)))
    with db() as con: con.execute('UPDATE products SET stock=? WHERE id=?',(qty,pid))
    log_action('Admin', 'manual_stock_update', f'{pid} stock set to {qty}')
    flash('Stock updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/order-status/<oid>')
def update_order(oid):
    status=request.form.get('status','Confirmed')
    if status not in ['Confirmed','Packed','Shipped','Delivered','Cancelled']: status='Confirmed'
    with db() as con: con.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
    notify(f'Order {oid} status updated to {status}.','info')
    log_action('Order Agent','update_order_status',f'{oid} → {status}')
    flash('Order status updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/scan-stock')
def scan_stock():
    tool_check_low_stock(); flash('Inventory scan completed by Inventory Agent.','success'); return redirect(url_for('admin'))

@app.post('/admin/read-notifications')
def read_notifications():
    with db() as con: con.execute('UPDATE notifications SET is_read=1')
    return redirect(url_for('admin'))

@app.route('/agent')
def agent_page(): return render_template('agent.html')

@app.post('/api/agent')
def agent_api():
    payload = request.get_json(silent=True) or {}
    message = str(payload.get('message', '')).strip()
    if not message:
        return jsonify({'reply': 'Please enter a message.'}), 400
    if len(message) > 1000:
        return jsonify({'reply': 'Please keep your message under 1000 characters.'}), 400
    is_owner = bool(session.get('upharz_owner_authenticated'))
    result = run_agent(message, is_owner=is_owner)
    return jsonify(result)

@app.route('/about')
def about(): return render_template('about.html')

def scheduled_inventory_scan():
    try:
        tool_check_low_stock()
        log_action('Scheduler Agent','scheduled_inventory_scan','Recurring autonomous stock scan completed')
    except Exception as exc:
        log_action('Scheduler Agent','scheduled_inventory_scan_error',str(exc),'error')

def start_scheduler():
    if BackgroundScheduler and os.getenv('DISABLE_SCHEDULER','0')!='1':
        scheduler=BackgroundScheduler(daemon=True)
        scheduler.add_job(scheduled_inventory_scan,'interval',hours=max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                          id='inventory_scan',replace_existing=True,max_instances=1,coalesce=True)
        scheduler.start()
        log_action('Scheduler Agent','scheduler_started',
                   f"Automatic inventory monitoring every {max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6')))} hours")
        return scheduler
    return None

init_db()
scheduler=start_scheduler()

if __name__ == '__main__':
    app.run(debug=True, port=int(os.getenv('PORT',5000)))
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3, json, os, re, uuid, hmac
try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:
    BackgroundScheduler = None
# No paid AI API is used. Agent commands run through local Python/SQLite tools.

BASE = Path(__file__).resolve().parent
DB = BASE / 'upharz.db'
app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change-this-secret-for-production')

PRODUCTS = [
    ('bouquet-01', 'Pastel Bloom Bouquet', 'Handmade fuzzy-wire flower bouquet in soft pastel shades.', 499, 12, 'Bouquets', '🌸'),
    ('keychain-01', 'Cute Chick Keychain', 'A tiny handmade chick charm, perfect for gifting.', 45, 30, 'Keychains', '🐥'),
    ('bookmark-01', 'Floral Bookmark', 'Lightweight handmade floral bookmark for book lovers.', 79, 18, 'Accessories', '🌷'),
    ('hairband-01', 'Fluffy Floral Hairband', 'A soft-touch floral hair accessory made by hand.', 149, 9, 'Accessories', '🎀'),
    ('magnet-01', 'Mini Flower Fridge Magnet', 'A cheerful handmade flower magnet for your space.', 99, 15, 'Accessories', '🌼'),
    ('bouquet-02', 'Sunshine Mini Bouquet', 'A compact yellow flower bouquet for little celebrations.', 299, 7, 'Bouquets', '🌻'),
]

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,name TEXT,description TEXT,price INTEGER,stock INTEGER,category TEXT,emoji TEXT);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,customer TEXT,email TEXT,phone TEXT,address TEXT,total INTEGER,status TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id TEXT,product_id TEXT,product_name TEXT,quantity INTEGER,unit_price INTEGER);
        CREATE TABLE IF NOT EXISTS agent_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,agent TEXT,action TEXT,details TEXT,status TEXT);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,message TEXT,kind TEXT,is_read INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        ''')
        count = con.execute('SELECT COUNT(*) FROM products').fetchone()[0]
        if count == 0:
            con.executemany('INSERT INTO products VALUES(?,?,?,?,?,?,?)', PRODUCTS)
        # Migrate persistent databases to the five storefront highlight categories.
        con.execute("UPDATE products SET category='Bouquets' WHERE id IN ('bouquet-01','bouquet-02')")
        con.execute("UPDATE products SET category='Keychains' WHERE id='keychain-01'")
        con.execute("UPDATE products SET category='Accessories' WHERE id IN ('bookmark-01','hairband-01','magnet-01')")
        con.execute("INSERT OR IGNORE INTO settings VALUES('low_stock_threshold','5')")

def log_action(agent, action, details, status='success'):
    with db() as con:
        con.execute('INSERT INTO agent_logs(created_at,agent,action,details,status) VALUES(?,?,?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M:%S %p'), agent, action, details, status))

def notify(message, kind='info'):
    with db() as con:
        con.execute('INSERT INTO notifications(created_at,message,kind) VALUES(?,?,?)',
                    (datetime.now().strftime('%d %b %Y, %I:%M %p'), message, kind))

# ---------------- AUTONOMOUS AGENT TOOLKIT ----------------
# The agent chooses and executes these tools based on events and user requests.
def tool_check_inventory(items):
    with db() as con:
        result = []
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            if not p or p['stock'] < qty:
                return False, f"Insufficient stock for {p['name'] if p else pid}. Available: {p['stock'] if p else 0}."
            result.append({'id': pid, 'name': p['name'], 'qty': qty, 'available': p['stock']})
    log_action('Order Agent', 'check_inventory', json.dumps(result))
    return True, result

def tool_create_order(customer, email, phone, address, items):
    ok, result = tool_check_inventory(items)
    if not ok:
        log_action('Order Agent', 'check_inventory', result, 'blocked')
        return None, result
    order_id = 'UPH-' + uuid.uuid4().hex[:7].upper()
    total = 0
    with db() as con:
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            total += p['price'] * qty
        con.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)',
                    (order_id, customer, email, phone, address, total, 'Confirmed', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        for pid, qty in items:
            p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            con.execute('INSERT INTO order_items(order_id,product_id,product_name,quantity,unit_price) VALUES(?,?,?,?,?)',
                        (order_id, pid, p['name'], qty, p['price']))
            con.execute('UPDATE products SET stock=stock-? WHERE id=?', (qty, pid))
    log_action('Order Agent', 'create_order', f'Created {order_id}; total ₹{total}; inventory updated')
    notify(f'Order {order_id} confirmed for {customer}. Total ₹{total}.', 'success')
    log_action('Notification Agent', 'create_notification', f'Order confirmation generated for {order_id}')
    tool_check_low_stock()
    return order_id, total

def tool_check_low_stock():
    with db() as con:
        threshold = int(con.execute("SELECT value FROM settings WHERE key='low_stock_threshold'").fetchone()[0])
        low = con.execute('SELECT name,stock FROM products WHERE stock<=?', (threshold,)).fetchall()
    if low:
        names = ', '.join(f"{p['name']} ({p['stock']} left)" for p in low)
        notify('Low stock alert: ' + names, 'warning')
        log_action('Inventory Agent', 'low_stock_scan', names)
    else:
        log_action('Inventory Agent', 'low_stock_scan', 'All products are above the low-stock threshold')
    return [dict(x) for x in low]

def tool_order_lookup(order_id):
    with db() as con:
        order = con.execute('SELECT * FROM orders WHERE id=?', (order_id.upper(),)).fetchone()
        if not order: return None
        items = con.execute('SELECT product_name,quantity,unit_price FROM order_items WHERE order_id=?', (order_id.upper(),)).fetchall()
    log_action('Customer Support Agent', 'lookup_order', f'Fetched status for {order_id.upper()}')
    return {'order': dict(order), 'items': [dict(x) for x in items]}

def tool_sales_summary():
    with db() as con:
        total = con.execute("SELECT COUNT(*) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        revenue = con.execute("SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'").fetchone()[0]
        best = con.execute('SELECT product_name,SUM(quantity) qty FROM order_items GROUP BY product_id ORDER BY qty DESC LIMIT 1').fetchone()
        recent = con.execute('SELECT COUNT(*) FROM orders WHERE created_at>=?', ((datetime.now()-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()[0]
    data = {'orders': total, 'revenue': revenue, 'best_seller': best['product_name'] if best else 'No sales yet', 'last_24h': recent}
    log_action('Sales Agent', 'sales_report', json.dumps(data))
    return data

# ---------------- MULTI-AGENT TOOL ORCHESTRATION ----------------
# The LLM chooses tools; these Python functions execute real SQLite operations.
AGENT_TOOLS = [
 {"type":"function","function":{"name":"inventory_scan","description":"Scan live product stock and identify low-stock products.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"sales_report","description":"Get actual sales, revenue, best seller and recent order count.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"order_lookup","description":"Look up an order using its exact order ID.","parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}},
 {"type":"function","function":{"name":"product_catalog","description":"Search live product names, prices and stock.","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
 {"type":"function","function":{"name":"create_restock_alert","description":"Create an admin restock alert for products at or below threshold; does not purchase stock.","parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"scheduler_status","description":"Check whether the background Scheduler Agent is active and its inventory scan interval.","parameters":{"type":"object","properties":{},"required":[]}}}
]

def agent_catalog(query=''):
    with db() as con:
        rows=con.execute("SELECT id,name,description,price,stock,category FROM products WHERE name LIKE ? OR category LIKE ? OR description LIKE ?",(f'%{query}%',f'%{query}%',f'%{query}%')).fetchall()
    data=[dict(x) for x in rows]
    log_action('Catalog Agent','product_catalog',f'Query={query}; matches={len(data)}')
    return data

def execute_tool(name,args):
    if name=='inventory_scan': return {'low_stock':tool_check_low_stock(),'catalog':agent_catalog('')}
    if name=='sales_report': return tool_sales_summary()
    if name=='order_lookup':
        result=tool_order_lookup(args.get('order_id',''))
        return result or {'error':'Order not found'}
    if name=='product_catalog': return agent_catalog(args.get('query',''))
    if name=='create_restock_alert':
        low=tool_check_low_stock()
        if low:
            summary=', '.join(f"{x['name']} ({x['stock']} left)" for x in low)
            notify('Restock task: '+summary,'warning')
            log_action('Inventory Agent','create_restock_alert',summary)
        return {'created':bool(low),'items':low}
    if name=='scheduler_status':
        active=bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        return {'active':active,'scan_interval_hours':max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                'task':'automatic low-stock inventory monitoring'}
    return {'error':'Unknown tool'}

def run_agent(message, is_owner=False):
    """
    Free, rule-based UPHARZ agent.
    This version uses the existing SQLite tools only and never calls a paid LLM API.
    Admin-only business information is available only to an authenticated owner.
    """
    text = (message or '').strip()
    low = text.lower()

    if not text:
        return {'reply': 'Please enter a message.', 'mode': 'free_rule_based', 'tools': []}

    # Order lookup: expose only status and total, not customer contact/address.
    match = re.search(r'(uph-[a-z0-9]+)', low)
    if match or any(x in low for x in ['track order', 'order status', 'where is my order']):
        if not match:
            return {
                'reply': 'Please enter your order ID (for example, UPH-123ABCD) so I can check its status.',
                'mode': 'free_rule_based', 'tools': []
            }
        order_id = match.group(1).upper()
        data = tool_order_lookup(order_id)
        if not data:
            reply = 'I could not find that order ID. Please check it and try again.'
            tools = []
        else:
            order = data['order']
            reply = f"Order {order_id} is currently {order['status']}. Order total: ₹{order['total']}."
            tools = [{'tool': 'order_lookup', 'result': {
                'order_id': order_id, 'status': order['status'], 'total': order['total']
            }}]
        return {'reply': reply, 'mode': 'free_rule_based', 'tools': tools}

    # Product search/catalogue is safe for both customers and the owner.
    product_terms = ['product', 'price', 'catalogue', 'catalog', 'bouquet',
                     'keychain', 'bookmark', 'hairband', 'magnet', 'show me',
                     'search', 'available items']
    if any(term in low for term in product_terms):
        query = ''
        for prefix in ['search for', 'search', 'find', 'show me', 'show']:
            if low.startswith(prefix + ' '):
                query = text[len(prefix):].strip()
                break
        # Generic catalogue requests should list everything.
        if any(x in low for x in ['all products', 'all items', 'catalogue', 'catalog', 'show products']):
            query = ''
        items = agent_catalog(query)
        if items:
            lines = [f"{x['name']} — ₹{x['price']} ({x['stock']} in stock)" for x in items]
            reply = 'Here are the matching UPHARZ products: ' + '; '.join(lines)
        else:
            reply = 'I could not find a matching product. Try a product name or category such as bouquet, keychain or accessories.'
        return {'reply': reply, 'mode': 'free_rule_based',
                'tools': [{'tool': 'product_catalog', 'result': items}]}

    # The following operational tools are private to the authenticated owner.
    admin_intents = {
        'sales': ['sales', 'revenue', 'report', 'best selling', 'best seller'],
        'restock_alert': ['create restock alert', 'restock alert', 'notify me about low stock'],
        'inventory': ['stock', 'inventory', 'low stock', 'restock'],
        'scheduler': ['scheduler', 'schedule', 'automatic scan', 'background task']
    }
    requested_admin_task = next(
        (name for name, words in admin_intents.items() if any(word in low for word in words)),
        None
    )

    if requested_admin_task and not is_owner:
        return {
            'reply': 'This is an owner-only store operation. Please sign in to the UPHARZ Admin Panel to access sales, inventory and scheduler reports.',
            'mode': 'free_rule_based', 'tools': []
        }

    if requested_admin_task == 'sales':
        d = tool_sales_summary()
        reply = (f"Sales report: {d['orders']} orders, ₹{d['revenue']} total revenue, "
                 f"{d['last_24h']} orders in the last 24 hours. Best seller: {d['best_seller']}.")
        result = d
    elif requested_admin_task == 'inventory':
        items = tool_check_low_stock()
        reply = 'Inventory scan complete. Low-stock products: ' + (
            ', '.join(f"{x['name']} ({x['stock']} left)" for x in items) if items else 'none'
        ) + '.'
        result = items
    elif requested_admin_task == 'scheduler':
        active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
        hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS', '6')))
        reply = f"Scheduler Agent is {'active' if active else 'inactive'}. Inventory scans are configured every {hours} hours."
        result = {'active': active, 'scan_interval_hours': hours}
    elif requested_admin_task == 'restock_alert':
        items = tool_check_low_stock()
        if items:
            summary = ', '.join(f"{x['name']} ({x['stock']} left)" for x in items)
            notify('Restock task: ' + summary, 'warning')
            log_action('Inventory Agent', 'create_restock_alert', summary)
            reply = 'Restock alert created for: ' + summary + '.'
        else:
            reply = 'No products are currently below the low-stock threshold, so no restock alert was needed.'
        result = {'created': bool(items), 'items': items}
    else:
        reply = ('I can help with product search and order tracking. '
                 'As the store owner, you can also ask me for a sales report, low-stock scan, '
                 'restock alert or scheduler status.')
        result = None

    log_action('Free Commerce Agent', 'handled_request', low[:200])
    return {'reply': reply, 'mode': 'free_rule_based',
            'tools': ([{'tool': requested_admin_task, 'result': result}] if result is not None else [])}


@app.context_processor
def inject_globals():
    with db() as con: count = con.execute('SELECT COUNT(*) FROM notifications WHERE is_read=0').fetchone()[0]
    return {'cart_count': sum(session.get('cart', {}).values()), 'notification_count': count}

@app.route('/')
def home():
    with db() as con: products = con.execute('SELECT * FROM products ORDER BY category,name').fetchall()
    collections = [
        {'name':'Bouquets','image':'sunflower-bouquet.jpg'},
        {'name':'Keychains','image':'chick-keychain.png'},
        {'name':'Pots','image':'teddy-bouquet.png'},
        {'name':'Cartoons','image':'character-keychain.png'},
        {'name':'Accessories','image':'floral-hairband.png'},
    ]
    return render_template('home.html', products=products, collections=collections,
        testimonial_images=['customer-story-01.png', 'customer-story-02.png', 'customer-story-03.png', 'customer-story-04.png', 'customer-story-05.png', 'customer-story-06.png', 'customer-story-07.png', 'customer-story-08.png', 'customer-story-09.png', 'customer-story-10.png', 'customer-story-11.png', 'customer-story-12.png', 'customer-story-13.png', 'customer-story-14.png', 'customer-story-15.png', 'customer-story-16.png', 'customer-story-17.png', 'customer-story-18.png', 'customer-story-19.png'])

@app.route('/product/<pid>')
def product(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error'); return redirect(url_for('home'))
    return render_template('product.html', p=p)

@app.post('/cart/add/<pid>')
def add_cart(pid):
    with db() as con: p = con.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p: flash('Product not found.', 'error')
    else:
        cart = session.get('cart', {}); cart[pid] = cart.get(pid, 0) + int(request.form.get('quantity', 1)); session['cart'] = cart
        flash(f"{p['name']} added to your cart.", 'success')
    return redirect(request.referrer or url_for('home'))

@app.route('/cart')
def cart():
    cart_data=[]; total=0
    with db() as con:
        for pid, qty in session.get('cart', {}).items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p:
                line=p['price']*qty; total+=line; cart_data.append({'product':p,'qty':qty,'line':line})
    return render_template('cart.html', cart=cart_data, total=total)

@app.post('/cart/remove/<pid>')
def remove_cart(pid):
    c=session.get('cart',{}); c.pop(pid,None); session['cart']=c; return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET','POST'])
def checkout():
    cart_items=session.get('cart',{})
    if not cart_items: return redirect(url_for('home'))
    if request.method=='POST':
        oid, result = tool_create_order(request.form['customer'],request.form['email'],request.form['phone'],request.form['address'],[(k,int(v)) for k,v in cart_items.items()])
        if not oid: flash(str(result),'error'); return redirect(url_for('cart'))
        session['cart']={}; return redirect(url_for('order_success', oid=oid))
    cart_data=[]; total=0
    with db() as con:
        for pid,qty in cart_items.items():
            p=con.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
            if p: total+=p['price']*qty; cart_data.append({'product':p,'qty':qty})
    return render_template('checkout.html',cart=cart_data,total=total)

@app.route('/order-success/<oid>')
def order_success(oid):
    data=tool_order_lookup(oid)
    if not data: return redirect(url_for('home'))
    return render_template('order_success.html',data=data)

@app.route('/track', methods=['GET','POST'])
def track():
    data=None
    if request.method=='POST': data=tool_order_lookup(request.form['order_id'])
    return render_template('track.html',data=data)



# ---------------- PRIVATE OWNER ACCESS ----------------
# Existing admin dashboard and management handlers are retained.
# Set ADMIN_USERNAME and ADMIN_PASSWORD in the deployment environment.
@app.before_request
def protect_owner_routes():
    if request.path == '/admin' or request.path.startswith('/admin/'):
        if not session.get('upharz_owner_authenticated'):
            return redirect(url_for('owner_login', next=request.path))

@app.route('/owner-login', methods=['GET', 'POST'])
def owner_login():
    if session.get('upharz_owner_authenticated'):
        return redirect(url_for('admin'))
    if request.method == 'POST':
        configured_username = os.getenv('ADMIN_USERNAME', '')
        configured_password = os.getenv('ADMIN_PASSWORD', '')
        username = request.form.get('username', '')
        password = request.form.get('password', '')
        if not configured_username or not configured_password:
            flash('Owner login is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD in Render environment variables.', 'error')
        elif hmac.compare_digest(username, configured_username) and hmac.compare_digest(password, configured_password):
            session['upharz_owner_authenticated'] = True
            flash('Welcome to your UPHARZ owner dashboard.', 'success')
            next_url = request.args.get('next', '')
            if next_url.startswith('/admin'):
                return redirect(next_url)
            return redirect(url_for('admin'))
        else:
            flash('Invalid owner username or password.', 'error')
    return render_template('owner_login.html')

@app.route('/owner-logout', methods=['POST'])
def owner_logout():
    session.pop('upharz_owner_authenticated', None)
    flash('You have been logged out of the owner dashboard.', 'success')
    return redirect(url_for('home'))

@app.route('/admin')
def admin():
    with db() as con:
        products=con.execute('SELECT * FROM products ORDER BY stock ASC').fetchall()
        orders=con.execute('SELECT * FROM orders ORDER BY created_at DESC LIMIT 12').fetchall()
        logs=con.execute('SELECT * FROM agent_logs ORDER BY id DESC LIMIT 12').fetchall()
        notifications=con.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 8').fetchall()
        stats=tool_sales_summary()
    scheduler_active = bool(scheduler and scheduler.running) if 'scheduler' in globals() else False
    scan_hours = max(1, int(os.getenv('INVENTORY_SCAN_HOURS','6')))
    return render_template('admin.html',products=products,orders=orders,logs=logs,notifications=notifications,
                           stats=stats,scheduler_active=scheduler_active,scan_hours=scan_hours)

@app.post('/admin/stock/<pid>')
def update_stock(pid):
    qty=max(0,int(request.form.get('stock',0)))
    with db() as con: con.execute('UPDATE products SET stock=? WHERE id=?',(qty,pid))
    log_action('Admin', 'manual_stock_update', f'{pid} stock set to {qty}')
    flash('Stock updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/order-status/<oid>')
def update_order(oid):
    status=request.form.get('status','Confirmed')
    if status not in ['Confirmed','Packed','Shipped','Delivered','Cancelled']: status='Confirmed'
    with db() as con: con.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
    notify(f'Order {oid} status updated to {status}.','info')
    log_action('Order Agent','update_order_status',f'{oid} → {status}')
    flash('Order status updated.','success'); return redirect(url_for('admin'))

@app.post('/admin/scan-stock')
def scan_stock():
    tool_check_low_stock(); flash('Inventory scan completed by Inventory Agent.','success'); return redirect(url_for('admin'))

@app.post('/admin/read-notifications')
def read_notifications():
    with db() as con: con.execute('UPDATE notifications SET is_read=1')
    return redirect(url_for('admin'))

@app.route('/agent')
def agent_page(): return render_template('agent.html')

@app.post('/api/agent')
def agent_api():
    payload = request.get_json(silent=True) or {}
    message = str(payload.get('message', '')).strip()
    if not message:
        return jsonify({'reply': 'Please enter a message.'}), 400
    if len(message) > 1000:
        return jsonify({'reply': 'Please keep your message under 1000 characters.'}), 400
    is_owner = bool(session.get('upharz_owner_authenticated'))
    result = run_agent(message, is_owner=is_owner)
    return jsonify(result)

@app.route('/about')
def about(): return render_template('about.html')

def scheduled_inventory_scan():
    try:
        tool_check_low_stock()
        log_action('Scheduler Agent','scheduled_inventory_scan','Recurring autonomous stock scan completed')
    except Exception as exc:
        log_action('Scheduler Agent','scheduled_inventory_scan_error',str(exc),'error')

def start_scheduler():
    if BackgroundScheduler and os.getenv('DISABLE_SCHEDULER','0')!='1':
        scheduler=BackgroundScheduler(daemon=True)
        scheduler.add_job(scheduled_inventory_scan,'interval',hours=max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6'))),
                          id='inventory_scan',replace_existing=True,max_instances=1,coalesce=True)
        scheduler.start()
        log_action('Scheduler Agent','scheduler_started',
                   f"Automatic inventory monitoring every {max(1,int(os.getenv('INVENTORY_SCAN_HOURS','6')))} hours")
        return scheduler
    return None

init_db()
scheduler=start_scheduler()

if __name__ == '__main__':
    app.run(debug=True, port=int(os.getenv('PORT',5000)))

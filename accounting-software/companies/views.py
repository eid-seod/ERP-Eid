import hmac
from datetime import date
from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session
from sqlalchemy import select
from database import get_session
from super_admin.models import PlatformSetting
from .config import COMPANY_TYPE_LABELS, LEGAL_FORM_LABELS, CURRENCIES, SINGLE_COMPANY_MODE, SINGLE_USER_EMAIL
from .chart_config import KIND_LABELS, PACK_LABELS
from .modules import modules_payload
from .accounting import accounts_for_company
from .journal import create_journal_entry, ledger, trial_balance
from .models import Company, CompanyMembership
from .storage import CompanyError, provision_company, company_workspace, read_company_chart, open_company_database, open_company_database_rw, _public_company

bp = Blueprint('companies', __name__, url_prefix='/companies')


def wants_json():
    return request.is_json or request.accept_mimetypes.best == 'application/json'


@bp.before_request
def protect():
    user = g.get('super_identity')
    if not user:
        return redirect('/login')
    if user.role not in {'user', 'admin'} and not (SINGLE_COMPANY_MODE and user.email.lower() == SINGLE_USER_EMAIL):
        from .storage import _record_denied
        if (request.view_args or {}).get('company_id'):
            _record_denied(user.id, request.view_args['company_id'], 'role_denied', request.remote_addr)
        abort(403)
    if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        expected, supplied = session.get('csrf_token'), request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
        if not isinstance(expected, str) or not expected or not isinstance(supplied, str) or not hmac.compare_digest(expected, supplied):
            abort(400, description='Invalid CSRF token.')


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@bp.context_processor
def context():
    return {'csrf_token': session.get('csrf_token', ''), 'type_labels': COMPANY_TYPE_LABELS, 'legal_labels': LEGAL_FORM_LABELS, 'currencies': CURRENCIES}


@bp.errorhandler(CompanyError)
def failure(error):
    if wants_json():
        return jsonify({'error': str(error), 'code': error.code}), error.status
    return render_template('companies/error.html', message=str(error)), error.status


def listing():
    with get_session() as db:
        query = select(Company).join(CompanyMembership, Company.id == CompanyMembership.company_id).where(CompanyMembership.user_id == g.super_identity.id, CompanyMembership.role == 'owner', CompanyMembership.status == 'active').order_by(Company.created_at.desc())
        rows = [_public_company(row) for row in db.scalars(query)]
        setting = db.get(PlatformSetting, 'max_companies_per_user')
        maximum = setting.integer_value if setting else None
        if not isinstance(maximum, int) or isinstance(maximum, bool) or not 1 <= maximum <= 100:
            raise CompanyError('Company limit configuration requires administrator review.', 503, 'invalid_company_limit')
    return rows, maximum


@bp.get('')
@bp.get('/')
def index():
    rows, maximum = listing()
    if wants_json(): return jsonify({'companies': rows, 'maximum': maximum})
    return render_template('companies/index.html', companies=rows, maximum=maximum, can_create=len(rows) < maximum)


@bp.route('/new', methods=['GET', 'POST'])
def new():
    if request.method == 'GET':
        rows, maximum = listing()
        if len(rows) >= maximum: return redirect('/companies')
        return render_template('companies/new.html', values={})
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data, dict): raise CompanyError('Enter valid company details.', 400, 'invalid_data')
    if not request.is_json:
        try: data['fiscal_year_start_month'] = int(data.get('fiscal_year_start_month', ''))
        except ValueError: raise CompanyError('Fiscal year start month must be between 1 and 12.', 400, 'invalid_fiscal_month')
    try:
        result = provision_company(g.super_identity.id, data, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    except CompanyError as error:
        if wants_json(): raise
        safe_values = {key: value for key, value in data.items() if key in {'name','company_type','legal_form','base_currency','fiscal_year_start_month','tax_id'} and isinstance(value, (str, int))}
        return render_template('companies/new.html', values=safe_values, error=str(error)), error.status
    session['company_id'] = result['id']
    if wants_json(): return jsonify({'company': result, 'redirect_url': '/dashboard'}), 201
    return redirect('/companies/' + str(result['id']))


@bp.post('/<int:company_id>/select')
def select_company(company_id):
    with get_session() as db:
        membership = db.scalar(select(CompanyMembership).where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.user_id == g.super_identity.id,
            CompanyMembership.role == 'owner',
            CompanyMembership.status == 'active',
        ))
    if not membership:
        abort(403)
    session['company_id'] = company_id
    if wants_json(): return jsonify({'company_id': company_id, 'redirect_url': '/dashboard'})
    return redirect('/dashboard')


@bp.get('/<int:company_id>')
def workspace(company_id):
    result = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    result['status'] = 'active'
    result['modules'] = modules_payload(result['company_type'])
    if wants_json(): return jsonify({'company': result})
    chart = read_company_chart(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    return render_template('companies/workspace.html', company=result, accounts=chart, modules=result['modules'], pack_labels=PACK_LABELS, kind_labels=KIND_LABELS)


@bp.get('/<int:company_id>/modules')
def company_modules(company_id):
    result = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    return jsonify({'company_id': company_id, 'company_type': result['company_type'], 'modules': modules_payload(result['company_type'])})


@bp.get('/<int:company_id>/chart-of-accounts')
def chart_of_accounts(company_id):
    accounts = read_company_chart(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    return jsonify({'accounts': accounts})


@bp.get('/<int:company_id>/modules/accounting/chart')
def accounting_module_chart(company_id):
    company = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    available = {module['key'] for module in modules_payload(company['company_type'])}
    if 'accounting' not in available:
        raise CompanyError('Accounting module is not enabled for this company type.', 404, 'module_unavailable')
    accounts = accounts_for_company(company['company_type'], company['legal_form'])
    return jsonify({'module': 'accounting', 'company_id': company_id, 'accounts': [account.to_dict() for account in accounts]})


@bp.post('/<int:company_id>/modules/accounting/journal-entries')
def create_accounting_journal_entry(company_id):
    company = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    data = request.get_json(silent=True)
    try:
        with open_company_database_rw(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr) as db:
            entry = create_journal_entry(db, company['company_type'], company['legal_form'], g.super_identity.id, data)
        return jsonify({'entry': entry}), 201
    except ValueError as error:
        return jsonify({'error': str(error)}), 400


@bp.get('/<int:company_id>/modules/accounting/ledger')
def accounting_ledger(company_id):
    company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    account_code = request.args.get('account_code') or None
    date_from = request.args.get('date_from') or None
    date_to = request.args.get('date_to') or None
    with open_company_database(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr) as db:
        rows = ledger(db, account_code=account_code, date_from=date_from, date_to=date_to)
    return jsonify({'company_id': company_id, 'account_code': account_code, 'ledger': rows})


@bp.get('/<int:company_id>/modules/accounting/trial-balance')
def accounting_trial_balance(company_id):
    company = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    date_from = request.args.get('date_from') or None
    date_to = request.args.get('date_to') or None
    with open_company_database(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr) as db:
        rows = trial_balance(db, company['company_type'], company['legal_form'], date_from, date_to)
    return jsonify({'company_id': company_id, 'rows': rows, 'total_debit': round(sum(row['debit_total'] for row in rows), 2), 'total_credit': round(sum(row['credit_total'] for row in rows), 2)})


@bp.route('/<int:company_id>/modules/accounting/journal', methods=['GET', 'POST'])
def accounting_journal_page(company_id):
    company = company_workspace(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr)
    accounts = [account.to_dict() for account in accounts_for_company(company['company_type'], company['legal_form']) if account.is_postable]
    error = None
    if request.method == 'POST':
        lines = []
        codes = request.form.getlist('account_code')
        debits = request.form.getlist('debit')
        credits = request.form.getlist('credit')
        descriptions = request.form.getlist('line_description')
        for index, code in enumerate(codes):
            lines.append({'account_code': code, 'debit': debits[index] if index < len(debits) else 0, 'credit': credits[index] if index < len(credits) else 0, 'description': descriptions[index] if index < len(descriptions) else ''})
        try:
            with open_company_database_rw(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr) as db:
                create_journal_entry(db, company['company_type'], company['legal_form'], g.super_identity.id, {'entry_date': request.form.get('entry_date'), 'description': request.form.get('description', ''), 'lines': lines})
            return redirect(f'/companies/{company_id}/modules/accounting/journal?saved=1')
        except ValueError as exc:
            error = str(exc)
    with open_company_database(company_id, g.super_identity.id, expected_epoch=session.get('session_epoch', 0), ip=request.remote_addr) as db:
        balances = trial_balance(db, company['company_type'], company['legal_form'])
    return render_template('companies/accounting.html', company=company, accounts=accounts, balances=balances, error=error, saved=request.args.get('saved') == '1', today=date.today().isoformat())

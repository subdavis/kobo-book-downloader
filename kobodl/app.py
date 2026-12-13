import os

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory

from kobodl import actions
from kobodl.globals import Globals
from kobodl.settings import User

app = Flask(__name__)


@app.route('/')
def index():
    return redirect('/user')


# check_url -> User started in InitiateLogin; the same DeviceId must finish activation.
_pending_users = {}


@app.route('/user', methods=['GET', 'POST'])
def users():
    error = None
    if request.method == 'POST':
        email = request.form.get('email')
        if email:
            user = User(Email=email)
            try:
                activation_url, activation_code = actions.InitiateLogin(user)
                _pending_users[activation_url] = user
                return jsonify(
                    {
                        'activation_url': 'https://www.kobo.com/activate',
                        'activation_code': activation_code,
                        'check_url': activation_url,
                        'email': email,
                    }
                )
            except Exception as err:
                error = str(err)
        else:
            error = 'email is required'
    users = Globals.Settings.UserList.users
    return render_template('users.j2', users=users, error=error)


@app.route('/user/check-activation', methods=['POST'])
def check_activation():
    data = request.get_json()
    check_url = data.get('check_url')
    email = data.get('email')

    if not check_url or not email:
        return jsonify({'error': 'Missing required parameters'}), 400

    user = _pending_users.get(check_url)
    if not user:
        # A fresh User would get a new DeviceId and reintroduce #172.
        return jsonify({'error': 'Login session expired, please start again'}), 400
    try:
        if actions.CheckActivation(user, check_url):
            Globals.Settings.UserList.users.append(user)
            _pending_users.pop(check_url, None)
            Globals.Settings.Save()
            return jsonify({'success': True})
        return jsonify({'success': False})
    except Exception as err:
        return jsonify({'error': str(err)}), 400


@app.route('/user/<userid>/remove', methods=['POST'])
def deleteUser(userid):
    user = Globals.Settings.UserList.getUser(userid)
    if not user:
        abort(404)
    Globals.Settings.UserList.users.remove(user)
    Globals.Settings.Save()
    return redirect('/user')


@app.route('/user/<userid>/book', methods=['GET'])
def getUserBooks(userid, error=None, success=None):
    user = Globals.Settings.UserList.getUser(userid)
    if not user:
        abort(404)
    books = actions.ListBooks([user], False, None)
    return render_template(
        'books.j2',
        books=books,
        error=error,
        success=success,
    )


@app.route('/user/<userid>/book/<productid>', methods=['GET'])
def downloadBook(userid, productid):
    user = Globals.Settings.UserList.getUser(userid)
    if not user:
        abort(404)
    outputDir = app.config.get('output_dir')
    os.makedirs(outputDir, exist_ok=True)
    # GetBookOrBooks always returns an absolute path
    outputFileName = actions.GetBookOrBooks(user, outputDir, productId=productid)
    absOutputDir, tail = os.path.split(outputFileName)
    # send_from_directory must be given an absolute path to avoid confusion
    # (relative paths are relative to root_path, not working dir)
    return send_from_directory(absOutputDir, tail, as_attachment=True, download_name=tail)


@app.route('/book', methods=['GET'])
def books():
    userlist = Globals.Settings.UserList.users
    books = actions.ListBooks(userlist, False, None)
    return render_template('books.j2', books=books)

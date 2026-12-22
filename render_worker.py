"""Background process, independent of the number/lifetime of web workers."""

import os
from flask import Flask
import render_queue as queue

if __name__ == '__main__':
    web = Flask('rman-render')
    web.secret_key = os.environ['SESSION_KEY']
    queue._flask_app = web
    queue._supervise()

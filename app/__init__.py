from flask import Flask
import os

def create_app():
    app = Flask(__name__)

    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
    app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max

    # 不再依赖 current_app 获取路径，直接使用绝对路径
    # 注册蓝图
    from app.routes import main_bp
    app.register_blueprint(main_bp)

    return app
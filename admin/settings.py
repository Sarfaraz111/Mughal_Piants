from flask import Blueprint, render_template, redirect, url_for, session, jsonify, request, current_app, send_from_directory, send_file
import io
from admin.routes import login_required
import os
from datetime import datetime
import shutil
import subprocess
from models import BusinessSettings
from extensions import db
from utils.audit_log import log_action

settings_bp = Blueprint('settings', __name__)

@settings_bp.route('/')
@login_required
def index():
    settings = BusinessSettings.query.first()
    if not settings:
        # Create default settings
        settings = BusinessSettings()
        db.session.add(settings)
        db.session.commit()
    
    return render_template('settings.html', settings=settings)

@settings_bp.route('/api/settings')
@login_required
def get_settings():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    settings = BusinessSettings.query.first()
    if not settings:
        # Create default settings
        settings = BusinessSettings()
        db.session.add(settings)
        db.session.commit()
    
    return jsonify({
        'business_name': settings.business_name,
        'address': settings.address or '',
        'phone': settings.phone or '',
        'email': settings.email or '',
        'tax_rate': float(settings.tax_rate),
        'currency': settings.currency,
        'invoice_prefix': settings.invoice_prefix,
        'purchase_prefix': settings.purchase_prefix,
        'receipt_footer': settings.receipt_footer or ''
    })

@settings_bp.route('/api/save-settings', methods=['POST'])
@login_required
def save_settings():
    try:
        data = request.get_json()
        settings = BusinessSettings.query.first()
        if not settings:
            settings = BusinessSettings()

        settings.business_name = data.get('business_name')
        settings.phone = data.get('phone')
        settings.email = data.get('email')
        settings.address = data.get('address')
        settings.currency = data.get('currency')
        settings.tax_rate = data.get('tax_rate')
        settings.invoice_prefix = data.get('invoice_prefix')
        settings.purchase_prefix = data.get('purchase_prefix')
        settings.receipt_footer = data.get('receipt_footer')

        db.session.add(settings)
        db.session.commit()

        # Log action
        log_action(
            action="Update Business Settings",
            module="Settings",
            target_id=settings.id,
            target_type="BusinessSettings",
            details=data
        )

        return jsonify({'success': True, 'message': 'Settings saved successfully'})
    except Exception as e:
        current_app.logger.error(f"Error saving settings: {e}")
        return jsonify({'success': False, 'message': 'Server error'}), 500

@settings_bp.route('/api/backup-database', methods=['POST'])
def backup_database():
    if request.method == 'POST':
        try:
            mysql_user = os.environ.get('MYSQL_USER')
            mysql_password = os.environ.get('MYSQL_PASSWORD')
            mysql_host = os.environ.get('MYSQL_HOST')
            mysql_db = os.environ.get('MYSQL_DB')

            if not all([mysql_user, mysql_password, mysql_host, mysql_db]):
                raise ValueError("MySQL environment variables not set correctly.")

            # Try to find mysqldump executable
            mysqldump_path = None
            for path in ['mysqldump', 'C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysqldump.exe',
                        'C:\\Program Files\\MySQL\\MySQL Server 5.7\\bin\\mysqldump.exe',
                        'C:\\xampp\\mysql\\bin\\mysqldump.exe']:
                try:
                    # Check if file exists (using pathlib for cross-platform compatibility)
                    from pathlib import Path
                    if Path(path).exists():
                        mysqldump_path = path
                        break
                except:
                    continue

            if not mysqldump_path:
                # Try to use 'mysqldump' and let subprocess handle the PATH lookup
                mysqldump_path = 'mysqldump'

            try:
                # Use subprocess.run with proper argument list and environment
                command = [
                    mysqldump_path,
                    f'-u{mysql_user}',
                    f'-h{mysql_host}',
                    mysql_db
                ]

                # Set up environment for subprocess (password in environment)
                env = os.environ.copy()
                env['MYSQL_PWD'] = mysql_password

                # Run mysqldump and capture output
                result = subprocess.run(command, capture_output=True, text=True, check=True, env=env)

                # Get the SQL content
                sql_content = result.stdout

                if not sql_content.strip():
                    return jsonify({'success': False, 'message': 'Backup generated empty file. Database may be empty or access denied.'})

                # Create a file-like object from the SQL content
                sql_file = io.BytesIO(sql_content.encode('utf-8'))

                # Generate timestamp for filename
                timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                filename = f'mugal_paints_backup_{timestamp}.sql'

                # Ensure the backup directory exists
                backup_dir = os.path.join(current_app.root_path, 'backups')
                os.makedirs(backup_dir, exist_ok=True)
                
                backup_filepath = os.path.join(backup_dir, filename)
                with open(backup_filepath, 'w', encoding='utf-8') as f:
                    f.write(sql_content)

                # Log action
                log_action(
                    action=f"Database Backup Created: {filename}",
                    module="Settings",
                    target_id=None,
                    target_type="Database",
                    details={"filename": filename}
                )

                return jsonify({'success': True, 'message': 'Backup created successfully', 'filename': filename})

            except FileNotFoundError:
                return jsonify({'success': False, 'message': 'mysqldump executable not found. Please ensure MySQL client tools are installed.'})
            except subprocess.CalledProcessError as e:
                return jsonify({'success': False, 'message': f'Error during backup: mysqldump failed - {e}. Command used: {" ".join(command)}'})
        except subprocess.CalledProcessError as e:
            current_app.logger.error(f"Error during mysqldump: {e}")
            return jsonify({'success': False, 'message': f'Error during backup: mysqldump failed - {e}'})
        except Exception as e:
            current_app.logger.error(f"Error during database backup: {e}")
            return jsonify({'success': False, 'message': f'Error during backup: {str(e)}'})

@settings_bp.route('/api/download-backup/<filename>')
def download_backup(filename):
    try:
        backup_dir = os.path.join(current_app.root_path, 'backups')
        return send_from_directory(backup_dir, filename, as_attachment=True)
    except Exception as e:
        current_app.logger.error(f"Error downloading backup file {filename}: {e}")
        return jsonify({'success': False, 'message': 'Error downloading backup file'}), 500

@settings_bp.route('/api/restore-database', methods=['POST'])
def restore_database():
    if request.method == 'POST':
        try:
            data = request.get_json()
            sql_content = data.get('sql_content')
            filename = data.get('filename', 'uploaded_backup.sql')

            if not sql_content:
                return jsonify({'success': False, 'message': 'No SQL content provided.'})

            mysql_user = os.environ.get('MYSQL_USER')
            mysql_password = os.environ.get('MYSQL_PASSWORD')
            mysql_host = os.environ.get('MYSQL_HOST')
            mysql_db = os.environ.get('MYSQL_DB')

            if not all([mysql_user, mysql_password, mysql_host, mysql_db]):
                raise ValueError("MySQL environment variables not set correctly.")

            # Set up environment for subprocess
            env = os.environ.copy()
            env['MYSQL_PWD'] = mysql_password

            # Try to find mysql executable
            mysql_path = None
            for path in ['mysql', 'C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysql.exe',
                        'C:\\Program Files\\MySQL\\MySQL Server 5.7\\bin\\mysql.exe',
                        'C:\\xampp\\mysql\\bin\\mysql.exe']:
                try:
                    from pathlib import Path
                    if Path(path).exists():
                        mysql_path = path
                        break
                except:
                    continue

            if not mysql_path:
                mysql_path = 'mysql'

            try:
                # Drop and recreate the database to ensure a clean restore
                drop_command = [
                    mysql_path,
                    f'-u{mysql_user}',
                    f'-h{mysql_host}',
                    '-e',
                    f'DROP DATABASE IF EXISTS {mysql_db}; CREATE DATABASE {mysql_db};'
                ]
                subprocess.run(drop_command, check=True, env=env)

                # Restore from provided SQL content using stdin
                restore_command = [
                    mysql_path,
                    f'-u{mysql_user}',
                    f'-h{mysql_host}',
                    mysql_db
                ]

                # Run mysql command with SQL content as stdin
                process = subprocess.run(
                    restore_command,
                    input=sql_content,
                    text=True,
                    check=True,
                    env=env
                )

            except FileNotFoundError:
                return jsonify({'success': False, 'message': 'mysql executable not found. Please ensure MySQL client tools are installed.'})
            except subprocess.CalledProcessError as e:
                return jsonify({'success': False, 'message': f'Error during restore: mysql command failed - {e}'})

            # Log action
            log_action(
                action=f"Database Restored from Content",
                module="Settings",
                target_id=None,
                target_type="Database",
                details={"filename": filename}
            )

            return jsonify({'success': True, 'message': f'Database restored successfully from {filename}!'})
        except subprocess.CalledProcessError as e:
            current_app.logger.error(f"Error during mysql restore: {e}")
            return jsonify({'success': False, 'message': f'Error during restore: mysql command failed - {e}'})
        except Exception as e:
            current_app.logger.error(f"Error during database restore: {e}")
            return jsonify({'success': False, 'message': f'Error during restore: {str(e)}'})

@settings_bp.route('/api/list-backups')
def list_backups():
    try:
        backup_dir = os.path.join(current_app.root_path, 'backups')
        if not os.path.exists(backup_dir):
            return jsonify({'success': True, 'backups': []})
        backup_files = sorted([f for f in os.listdir(backup_dir) if f.endswith('.sql')], reverse=True)
        return jsonify({'success': True, 'backups': backup_files})
    except Exception as e:
        current_app.logger.error(f"Error listing backups: {e}")
        return jsonify({'success': False, 'message': f'Error listing backups: {str(e)}'})

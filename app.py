import os
import sqlite3
import io
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, send_file, jsonify, session

app = Flask(__name__)
app.secret_key = os.environ.get('APP_SECRET_KEY', 'dev-secret-key')

PADDLE_API_KEY = os.environ.get('PADDLE_API_KEY', '')
PADDLE_PRICE_ID = os.environ.get('PADDLE_PRICE_ID', '')
PADDLE_SANDBOX = os.environ.get('PADDLE_SANDBOX', 'true').lower() == 'true'

DB_PATH = os.path.join(os.path.dirname(__file__), 'data.db')


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            company TEXT,
            sections TEXT NOT NULL,
            created_at TEXT NOT NULL,
            paid INTEGER DEFAULT 0
        )
    ''')
    conn.commit()
    conn.close()


@app.route('/')
def index():
    return render_template('index.html',
                           paddle_price_id=PADDLE_PRICE_ID,
                           paddle_sandbox=PADDLE_SANDBOX)


@app.route('/save-report', methods=['POST'])
def save_report():
    title = request.form.get('title', '').strip()
    author = request.form.get('author', '').strip()
    company = request.form.get('company', '').strip()
    sections_raw = request.form.getlist('section_title')
    contents_raw = request.form.getlist('section_content')

    if not title or not author:
        return redirect(url_for('index'))

    import json
    sections = json.dumps([
        {'title': t, 'content': c}
        for t, c in zip(sections_raw, contents_raw)
        if t.strip()
    ])

    conn = get_db()
    cur = conn.execute(
        'INSERT INTO reports (title, author, company, sections, created_at) VALUES (?, ?, ?, ?, ?)',
        (title, author, company, sections, datetime.utcnow().isoformat())
    )
    report_id = cur.lastrowid
    conn.commit()
    conn.close()

    session['pending_report_id'] = report_id
    return redirect(url_for('checkout'))


@app.route('/checkout')
def checkout():
    report_id = session.get('pending_report_id')
    if not report_id:
        return redirect(url_for('index'))
    return render_template('checkout.html',
                           report_id=report_id,
                           paddle_price_id=PADDLE_PRICE_ID,
                           paddle_sandbox=PADDLE_SANDBOX)


@app.route('/payment-complete', methods=['POST'])
def payment_complete():
    report_id = request.json.get('report_id')
    if report_id:
        conn = get_db()
        conn.execute('UPDATE reports SET paid = 1 WHERE id = ?', (report_id,))
        conn.commit()
        conn.close()
        session['paid_report_id'] = report_id
    return jsonify({'status': 'ok'})


@app.route('/download/<int:report_id>')
def download(report_id):
    conn = get_db()
    row = conn.execute('SELECT * FROM reports WHERE id = ? AND paid = 1', (report_id,)).fetchone()
    conn.close()

    paid_id = session.get('paid_report_id')
    if not row or (paid_id != report_id and paid_id != str(report_id)):
        return redirect(url_for('index'))

    pdf_bytes = generate_pdf(dict(row))
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"report-{report_id}.pdf"
    )


def generate_pdf(report):
    import json
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable, Table, TableStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=2.5*cm, rightMargin=2.5*cm,
                            topMargin=2.5*cm, bottomMargin=2.5*cm)

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('ReportTitle', parent=styles['Title'],
                                  fontSize=24, textColor=colors.HexColor('#1e3a5f'),
                                  spaceAfter=6, alignment=TA_CENTER)
    subtitle_style = ParagraphStyle('Subtitle', parent=styles['Normal'],
                                     fontSize=11, textColor=colors.HexColor('#555555'),
                                     alignment=TA_CENTER, spaceAfter=4)
    heading_style = ParagraphStyle('SectionHead', parent=styles['Heading2'],
                                    fontSize=13, textColor=colors.HexColor('#1e3a5f'),
                                    spaceBefore=14, spaceAfter=4)
    body_style = ParagraphStyle('Body', parent=styles['Normal'],
                                 fontSize=10, leading=15, textColor=colors.HexColor('#333333'))

    story = []
    story.append(Spacer(1, 0.5*cm))
    story.append(Paragraph(report['title'], title_style))
    meta = report['author']
    if report.get('company'):
        meta += f" &bull; {report['company']}"
    meta += f" &bull; {report['created_at'][:10]}"
    story.append(Paragraph(meta, subtitle_style))
    story.append(Spacer(1, 0.3*cm))
    story.append(HRFlowable(width='100%', thickness=2, color=colors.HexColor('#1e3a5f')))
    story.append(Spacer(1, 0.5*cm))

    sections = json.loads(report['sections'])
    for sec in sections:
        story.append(Paragraph(sec['title'], heading_style))
        story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#cccccc')))
        story.append(Spacer(1, 0.2*cm))
        for para in sec['content'].split('\n'):
            if para.strip():
                story.append(Paragraph(para.strip(), body_style))
                story.append(Spacer(1, 0.15*cm))

    story.append(Spacer(1, 1*cm))
    story.append(HRFlowable(width='100%', thickness=1, color=colors.HexColor('#cccccc')))
    footer_style = ParagraphStyle('Footer', parent=styles['Normal'],
                                   fontSize=8, textColor=colors.grey, alignment=TA_CENTER)
    story.append(Paragraph('Generated with PDF Report Generator', footer_style))

    doc.build(story)
    return buf.getvalue()


@app.route('/success')
def success():
    report_id = session.get('paid_report_id')
    return render_template('success.html', report_id=report_id)


@app.route('/cancel')
def cancel():
    return render_template('cancel.html')


@app.route('/health')
def health():
    return jsonify({'status': 'ok'}), 200


if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
else:
    init_db()

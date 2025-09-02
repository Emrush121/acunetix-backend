from fastapi import FastAPI, HTTPException, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from sqlalchemy import create_engine, Column, Integer, String, Text
from sqlalchemy.orm import sessionmaker, declarative_base, Session
import os
from io import BytesIO
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

DATABASE_URL = "sqlite:///./app.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()

class Scan(Base):
    __tablename__ = "scans"
    id = Column(Integer, primary_key=True, index=True)
    target = Column(String(512), nullable=False)
    profile_id = Column(String(64), nullable=False, default="full")
    status = Column(String(32), nullable=False, default="queued")
    report = Column(Text, nullable=True)

Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

app = FastAPI(title="Acunetix Demo API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # për demo; në prod limito me domain-in e Netlify
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_BUILD = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "acunetix-frontend", "build"))
if os.path.isdir(FRONTEND_BUILD):
    app.mount("/app", StaticFiles(directory=FRONTEND_BUILD, html=True), name="app")

DEMO_USER = ("u", "p")
DEMO_TOKEN = "demo-token"

def require_token(x_auth: Optional[str] = Header(default=None)) -> str:
    if not x_auth or x_auth.strip() != DEMO_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return x_auth

class LoginBody(BaseModel):
    username: str
    password: str

class CreateScanBody(BaseModel):
    target: str
    profile_id: str = "full"

class ScanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    target: str
    profile_id: str
    status: str
    report: Optional[str] = None

@app.post("/login")
def login(body: LoginBody):
    if (body.username, body.password) == DEMO_USER:
        return {"token": DEMO_TOKEN}
    raise HTTPException(status_code=401, detail="Bad credentials")

@app.get("/scans", response_model=List[ScanOut])
def list_scans(x_auth: str = Depends(require_token), db: Session = Depends(get_db)):
    return db.query(Scan).order_by(Scan.id.desc()).all()

@app.post("/scans", response_model=ScanOut)
def create_scan(body: CreateScanBody, x_auth: str = Depends(require_token), db: Session = Depends(get_db)):
    item = Scan(target=body.target.strip(), profile_id=body.profile_id.strip(), status="queued")
    db.add(item)
    db.commit()
    db.refresh(item)
    return item

@app.get("/scans/{scan_id}", response_model=ScanOut)
def get_scan(scan_id: int, x_auth: str = Depends(require_token), db: Session = Depends(get_db)):
    item = db.query(Scan).filter(Scan.id == scan_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Scan not found")
    return item

@app.post("/scans/{scan_id}/advance", response_model=ScanOut)
def advance_scan(scan_id: int, x_auth: str = Depends(require_token), db: Session = Depends(get_db)):
    item = db.query(Scan).filter(Scan.id == scan_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Scan not found")
    transitions = {"queued": "running", "running": "finished", "finished": "finished"}
    item.status = transitions.get(item.status, "finished")
    if item.status == "finished" and not item.report:
        item.report = f"Report for {item.target} (profile: {item.profile_id}) — demo content."
    db.commit()
    db.refresh(item)
    return item

@app.get("/scans/{scan_id}/report.pdf")
def report_pdf(scan_id: int, x_auth: str = Depends(require_token), db: Session = Depends(get_db)):
    item = db.query(Scan).filter(Scan.id == scan_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Scan not found")
    if item.status != "finished":
        raise HTTPException(status_code=400, detail="Report available only when status is 'finished'.")

    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    c.setTitle(f"Scan Report #{item.id}")
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, height - 72, f"Scan Report #{item.id}")
    c.setFont("Helvetica", 12)
    c.drawString(72, height - 100, f"Target: {item.target}")
    c.drawString(72, height - 120, f"Profile: {item.profile_id}")
    c.drawString(72, height - 140, f"Status: {item.status}")
    c.drawString(72, height - 170, "Summary:")
    text = c.beginText(72, height - 190)
    text.setFont("Helvetica", 11)
    for line in (item.report or "No details.").splitlines():
        text.textLine(line)
    c.drawText(text)
    c.showPage()
    c.save()

    buffer.seek(0)
    return Response(content=buffer.read(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="scan-{item.id}.pdf"'})

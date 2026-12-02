"""Animate the two clauses of archived Q01 through EV-ARAG.

Run with Python, Pillow, NumPy and FFmpeg (libx264).
"""
import math
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from scene import CORRECTIVE_CANDIDATES, INITIAL_SOURCES, QUESTION, RELEASE_ANSWER, RELEASE_CITATIONS


OUT = Path(__file__).resolve().parents[2] / "media/previous-flight/ev-arag-flight.mp4"
W, H, FPS, SECONDS = 1280, 720, 24, 58
PAPER, MUTED = (242, 239, 223), (157, 174, 185)
CYAN, AMBER, GREEN = (119, 217, 239), (255, 187, 115), (157, 230, 177)
INTAKE = [QUESTION[0].split(" for diagnosing"), QUESTION[1].split(" when imaging")]
CLAUSES = [(INTAKE[0][0], "for diagnosing"+INTAKE[0][1]),
           (INTAKE[1][0], "when imaging"+INTAKE[1][1])]
ANSWERS = RELEASE_ANSWER.split(". ", 1)
ANSWERS[0] += "."
STAGES = [
    (0, "Query intake", "One question about imaging for knee osteoarthritis."),
    (5, "Hydrogen   /   Plan", "The planner turns each request into an obligation the answer must satisfy."),
    (13, "MiniLM   /   Retrieve", "The first search returns a shared bundle of eight guideline evidence units."),
    (19, "Decision-1   /   PRE 01", "The bundle covers inappropriate tests. Support for the first-line test is still partial."),
    (25, "Corrective retrieval", "O2 triggers one targeted search. The controller keeps pinned support while repacking the bundle."),
    (32, "Decision-1   /   PRE 02", "Both obligations now have sufficient evidence to draft an answer."),
    (37, "Hydrogen   /   Draft and decompose", "The two answer clauses belong to a single verification unit, U1."),
    (44, "Decision-1   /   POST", "Decision-1 checks U1 against its cited evidence. The trace records that Neon review was skipped."),
    (51, "Controller   /   Release", "The release policy publishes U1 with its three citation IDs."),
]
rng = np.random.default_rng(12)
dust = rng.uniform([0, 0, 0], [W, H, 1], (200, 3))
yy, xx = np.mgrid[:H,:W]
glow = np.exp(-((xx-900)/570)**2-((yy-300)/310)**2)
BASE = np.uint8(np.stack([8+4*glow, 15+15*glow, 24+18*glow], axis=-1))


@lru_cache(maxsize=180)
def font(size, serif=False):
    for name in (("georgia.ttf","DejaVuSerif.ttf") if serif else ("bahnschrift.ttf","DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise RuntimeError("Install Georgia and Bahnschrift or DejaVu fonts")


def ease(t, start, end):
    u = min(1, max(0, (t-start)/(end-start)))
    return u*u*(3-2*u)


def mix(a,b,u):
    return np.asarray(a)*(1-u)+np.asarray(b)*u


def color(a,b,u):
    return tuple(map(int,mix(a,b,u)))


def path(start,end,u,bend):
    return mix(start,end,u)+[0,bend*math.sin(math.pi*u),0]


class Frame:
    def __init__(self,t):
        self.t=t
        self.canvas=Image.fromarray(BASE.copy())
        self.d=ImageDraw.Draw(self.canvas)
        # Dolly and lateral camera sway. Depth is relative to the typography plane.
        self.eye=np.array([47*math.sin(.15*t),21*math.cos(.2*t),-32*math.cos(.28*t)])
        for x,y,z in dust:
            px=(x-t*(5+18*z)-self.eye[0]*z)%W
            py=(y-self.eye[1]*z)%H
            self.d.point((px,py),fill=color((35,55,65),(90,125,135),z))

    def project(self,p):
        x,y,z=p
        f=800/(800+z-self.eye[2])
        return (640+(x-640-self.eye[0])*f,330+(y-330-self.eye[1])*f),f

    def text(self,p,words,size,ink=PAPER,serif=False):
        xy,f=self.project(p)
        self.d.text(xy,words,font=font(max(10,round(size*f)),serif),fill=ink,anchor="lm")

    def wire(self,a,b,bend,ink,phase):
        points=[self.project(path(a,b,u,bend))[0] for u in np.linspace(0,1,38)]
        self.d.line(points,fill=color((10,21,29),ink,.45),width=2)
        for i in range(4):
            x,y=self.project(path(a,b,(phase+i/4)%1,bend))[0]
            self.d.ellipse((x-2,y-2,x+2,y+2),fill=ink)

    def clauses(self):
        t=self.t
        fold=ease(t,5,10)
        reform=ease(t,9,12)
        draft=ease(t,36,40)
        texts=["Identify inappropriate tests","Identify the first-line test"]
        conditions=["for diagnosing knee OA","when imaging is warranted"]
        for i,ink in enumerate((CYAN,AMBER)):
            # The actual query glyphs survive the split, then crossfade into planner wording.
            p=mix((272,223+94*i,0),(98,216+163*i,-15),fold)
            p=mix(p,(118,245+i*88,0),draft)
            self.text(p+[0,-35,0],["O1   /   DIAGNOSTIC TESTS","O2   /   FIRST-LINE TEST"][i],17,
                      color((9,17,26),ink,fold*(1-draft)))
            for j,line in enumerate(CLAUSES[i]):
                q=p+[0,j*47,0]
                if reform<1:
                    self.text(q,line,round(41-9*fold),color((9,17,26),color(PAPER,ink,fold),1-reform),True)
            if reform and draft<1:
                alpha=reform*(1-draft)
                self.text(p,texts[i],31,color((9,17,26),PAPER,alpha),True)
                self.text(p+[0,43,0],conditions[i],24,color((9,17,26),ink,alpha))
            if draft:
                phrase=ANSWERS[i]
                n=round(len(phrase)*ease(t,36.4+i*.9,40+i*.9))
                self.text(p,phrase[:n],31,color((9,17,26),ink,draft),True)

    def evidence(self):
        t=self.t
        if not 12<t<37:
            return
        corrective=t>=25
        count=CORRECTIVE_CANDIDATES if corrective else sum(n for _,n in INITIAL_SOURCES)
        start=25 if corrective else 12
        fade=1-ease(t,35,37)
        ink=AMBER if corrective else CYAN
        title="Corrective candidates" if corrective else "Initial evidence bundle"
        self.text((783,142,5),title,27,color((9,17,26),PAPER,fade),True)
        sources=[src for src,n in INITIAL_SOURCES for _ in range(n)]
        for i in range(count):
            u=ease(t,start+i*.12,start+1.9+i*.12)
            q=path((1250,290,350),(785+(i//4)*183,215+(i%4)*52,6),u,-55)
            x,y=self.project(q)[0]
            self.d.rounded_rectangle((x,y-16,x+149,y+17),radius=5,fill=(21,37,48),outline=color((21,37,48),ink,.6*fade))
            label=f"Candidate {i+1:02}" if corrective else sources[i]
            self.d.text((x+11,y),label,font=font(17),anchor="lm",fill=color((21,37,48),PAPER,u*fade))
        if 19<t<36:
            for i in range(2):
                label="SUFFICIENT" if i==0 or t>=32 else "PARTIAL"
                tint=GREEN if label=="SUFFICIENT" else AMBER
                self.text((98,301+i*163,-15),label,17,tint)
            if 25<t<32:
                self.text((815,452,0),"Pinned evidence retained",19,GREEN)
                self.wire((450,403,0),(775,360,5),32,AMBER,t*.5)
        elif t>15:
            for i in range(2):
                self.wire((770,290,8),(455,230+162*i,0),(-1)**i*24,CYAN,t*.41)

    def release(self):
        t=self.t
        if t<37:
            return
        u=ease(t,37,41)
        self.text((118,165,0),"U1   /   "+("RELEASED ANSWER" if t>=51 else "ONE CLAIM UNIT"),20,color((9,17,26),PAPER,u))
        # Bracket both draft clauses together, preserving the archived unit boundary.
        bracket=[(102,215,0),(83,215,0),(83,215+154*u,0),(102,215+154*u,0)]
        self.d.line([self.project(p)[0] for p in bracket],fill=color((9,17,26),GREEN,u),width=3)
        if 43<t<51:
            for i,label in enumerate(("Supported","Citations entail U1","No counter-evidence")):
                f=ease(t,43+i*.75,44.2+i*.75)
                p=mix((240+320*i,480,120),(118+318*i,435,0),f)
                self.text(p,label,23,color((9,17,26),GREEN,f))
        if t>=51:
            self.text((118,427,0),"FULL",23,GREEN)
            for i,(source,ref) in enumerate(RELEASE_CITATIONS):
                f=ease(t,51+i*.23,52.5+i*.23)
                p=mix((720,500,160),(240+i*240,427,0),f)
                self.text(p,source+"  /  "+ref,21,color((9,17,26),PAPER,f))

    def draw(self):
        self.clauses()
        self.evidence()
        self.release()
        t=self.t
        self.d.text((48,34),"EV-ARAG     /     Q01",font=font(20),fill=PAPER)
        self.d.text((W-48,38),"ARCHIVED RUN   /   PARAPHRASED",font=font(16),fill=MUTED,anchor="ra")
        self.d.line((48,79,W-48,79),fill=(43,62,73))
        _,agent,caption=next(ch for ch in reversed(STAGES) if t>=ch[0])
        self.d.rectangle((0,550,W,H),fill=(8,15,24))
        self.d.line((48,550,W-48,550),fill=(47,68,81))
        self.d.line((48,550,48+(W-96)*t/SECONDS,550),fill=CYAN,width=2)
        self.d.text((48,577),agent,font=font(33,True),fill=PAPER)
        self.d.text((50,640),caption,font=font(21),fill=MUTED)
        return self.canvas


if __name__=="__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    cmd=["ffmpeg","-loglevel","error","-y","-f","rawvideo","-pixel_format","rgb24",
         "-video_size",f"{W}x{H}","-framerate",str(FPS),"-i","-","-c:v","libx264",
         "-preset","fast","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart",str(OUT)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as encoder:
        for n in range(FPS*SECONDS):
            encoder.stdin.write(Frame(n/FPS).draw().tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("Encoding failed")

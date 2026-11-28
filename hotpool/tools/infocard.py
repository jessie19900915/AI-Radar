"""Editorial info card (cream paper, serif title, comparison table, red callout).
Usage: python3 infocard.py spec.json out.png
Inline color markup in cells/callout: {g:绿色字} {r:红色字} {b:加粗}
"""
import json, sys, re
from PIL import Image, ImageDraw, ImageFont
D='/workspace/tools/'
BG=(245,241,232); CARD=(253,252,247); LINE=(226,220,208); INK=(40,36,32); GREY=(140,132,120)
GREEN=(76,130,70); RED=(208,78,52); ACC=(217,119,87)
S=2
def F(n,s): return ImageFont.truetype(D+n,s*S)
SERIF=lambda s:F('NotoSerifSC.otf',s); SANS=lambda s:F('NotoSansSC-R.otf',s); MED=lambda s:F('NotoSansSC-M.otf',s); BOLD=lambda s:F('NotoSansSC.otf',s)
def segs(t):
    out=[]; pos=0
    for m in re.finditer(r'\{([grb]):(.*?)\}',t):
        if m.start()>pos: out.append((t[pos:m.start()],None))
        out.append((m.group(2),m.group(1))); pos=m.end()
    if pos<len(t): out.append((t[pos:],None))
    return out
def wrap(d,t,font,bfont,w):
    # returns lines of [(text,tag)]
    lines=[[]]; cur=0
    for txt,tag in segs(t):
        f=bfont if tag else font
        for ch in txt:
            if ch=='\n': lines.append([]); cur=0; continue
            cw=d.textlength(ch,font=f)
            if cur+cw>w and lines[-1]: lines.append([]); cur=0
            if lines[-1] and lines[-1][-1][1]==tag: lines[-1][-1]=(lines[-1][-1][0]+ch,tag)
            else: lines[-1].append((ch,tag))
            cur+=cw
    return lines
def draw_lines(d,x,y,lines,font,bfont,lh,base=None):
    base=INK if base is None else base
    for ln in lines:
        cx=x
        for txt,tag in ln:
            f=bfont if tag else font
            col={'g':GREEN,'r':RED,'b':INK}.get(tag,base) if base!='dark' else CALLTXT
            if base=='dark' and tag: f=f
            d.text((cx,y),txt,font=f,fill=col); cx+=d.textlength(txt,font=f)
        y+=lh
    return y
THEMES={'paper':None,'sky':dict(BG=(232,242,253),CARD=(255,255,255),LINE=(208,224,242),INK=(22,40,66),GREY=(110,130,155),GREEN=(36,110,230),RED=(232,72,72),ACC=(36,110,230)),'vk':dict(BG=(17,20,24),CARD=(26,31,38),LINE=(46,53,63),INK=(236,238,241),GREY=(130,140,152),GREEN=(198,244,50),RED=(255,107,87),ACC=(198,244,50))}
def render(spec,out):
    global BG,CARD,LINE,INK,GREY,GREEN,RED,ACC
    th=THEMES.get(spec.get('theme','paper'))
    if th: BG,CARD,LINE,INK,GREY,GREEN,RED,ACC=[th[k] for k in ['BG','CARD','LINE','INK','GREY','GREEN','RED','ACC']]
    vk=bool(th)
    global CALLTXT
    CALLTXT=(255,255,255) if spec.get('theme')=='sky' else BG
    W=800*S; pad=48*S
    im=Image.new('RGB',(W,3000*S),BG); d=ImageDraw.Draw(im)
    y=44*S; x=pad
    if vk:
        tag=spec.get('tag','AI 快讯')
        tw_=d.textlength(tag,font=BOLD(12))
        d.rounded_rectangle([pad,y,pad+tw_+24*S,y+26*S],13*S,fill=GREEN)
        d.text((pad+12*S,y+3*S),tag,font=BOLD(12),fill=CALLTXT)
        d.text((pad+tw_+36*S,y+4*S),'VkDream',font=MED(12),fill=GREY)
        y+=46*S
    if spec.get('icon'):
        d.text((x,y-4*S),spec['icon'],font=BOLD(34),fill=ACC); x+=d.textlength(spec['icon'],font=BOLD(34))+10*S
    TF=BOLD(32) if vk else SERIF(30)
    tl=wrap(d,spec['title'],TF,TF,W-pad-x)
    y=draw_lines(d,x,y,tl,TF,TF,46*S)
    if spec.get('subtitle'):
        y+=4*S; d.text((pad,y),spec['subtitle'],font=SANS(12),fill=GREY); y+=26*S
    y+=14*S
    cols=spec.get('columns'); rows=spec['rows']
    lw=spec.get("label_w",96)*S; tw=W-2*pad; ncol=len(rows[0])-1; cw=(tw-lw)//ncol
    f=SANS(14); bf=MED(14); lh=24*S; cp=16*S
    top=y; ys=[]
    # measure
    hh=0
    if cols: hh=40*S
    heights=[]
    for r in rows:
        h=max(len(wrap(d,c,f,bf,cw-2*cp)) for c in r[1:])*lh+2*cp
        heights.append(max(h,52*S))
    total=hh+sum(heights)
    d.rounded_rectangle([pad,top,W-pad,top+total],10*S,fill=CARD,outline=LINE,width=S*1)
    yy=top
    if cols:
        for i,c in enumerate(cols):
            cx=pad+lw+i*cw+cp
            d.text((cx,yy+12*S),c,font=BOLD(12) if vk else SANS(12),fill=((GREEN if spec.get('mono_header') else ([RED,GREEN] if spec.get('swap_header_colors') else [GREEN,RED])[i%2]) if vk else GREY))
        yy+=hh; d.line([pad,yy,W-pad,yy],fill=LINE,width=S)
    for r,h in zip(rows,heights):
        lab=wrap(d,r[0],BOLD(14),BOLD(14),lw-2*cp)
        draw_lines(d,pad+cp,yy+(h-len(lab)*lh)//2,lab,BOLD(14),BOLD(14),lh)
        for i,c in enumerate(r[1:]):
            cx=pad+lw+i*cw
            if i: d.line([cx,yy,cx,yy+h],fill=LINE,width=S)
            ls=wrap(d,c,f,bf,cw-2*cp)
            draw_lines(d,cx+cp,yy+(h-len(ls)*lh)//2,ls,f,bf,lh)
        yy+=h
        if r is not rows[-1]: d.line([pad,yy,W-pad,yy],fill=LINE,width=S)
    d.line([pad+lw,top,pad+lw,top+total],fill=LINE,width=S)
    y=top+total+28*S
    if spec.get('callout'):
        if vk:
            ls=wrap(d,spec['callout'],BOLD(16),BOLD(16),tw-44*S)
            h=len(ls)*28*S+32*S
            d.rounded_rectangle([pad,y,W-pad,y+h],10*S,fill=GREEN)
            draw_lines(d,pad+22*S,y+16*S,ls,BOLD(16),BOLD(16),28*S,base='dark'); y+=h+26*S
        else:
            ls=wrap(d,spec['callout'],MED(15),BOLD(15),tw-24*S)
            h=len(ls)*26*S
            d.rectangle([pad,y,pad+4*S,y+h],fill=RED)
            draw_lines(d,pad+20*S,y,ls,MED(15),BOLD(15),26*S,base=(70,62,55)); y+=h+30*S
    if spec.get('handle'):
        t=spec['handle']+(' · QAQ' if vk else ''); fh=MED(12) if vk else SANS(11)
        d.text((W-pad-d.textlength(t,font=fh),y),t,font=fh,fill=ACC if not vk else GREY); y+=24*S
    y+=16*S
    im.crop((0,0,W,y)).save(out)
if __name__=='__main__':
    render(json.load(open(sys.argv[1])),sys.argv[2])

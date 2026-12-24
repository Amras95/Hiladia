"""Cara dibujada (de nadie). gx, gy en -1..1: hacia dónde miran los iris."""
import numpy as np, cv2
def face(gx=0,gy=0,dx=0,dy=0,k=1.0,giro=0,w=640,h=480,ss=2):
    W,H=w*ss,h*ss; im=np.full((H,W,3),(150,140,130),np.uint8); cx,cy=(w/2+dx)*ss,(h/2+dy)*ss; u=ss*k
    P=lambda x,y:(int(cx+x*u),int(cy+y*u)); E=lambda x,y,a,b,c,s=0,e=360,t=-1:cv2.ellipse(im,P(x,y),(int(a*u),int(b*u)),0,s,e,c,t,cv2.LINE_AA)
    skin=(150,180,225)
    E(0,-20,98,125,(35,45,60)); cv2.rectangle(im,P(-38,80),P(38,200),(130,160,205),-1); E(0,215,170,65,(110,70,50))
    E(0,0,80,110,skin); E(-82,5,12,24,(135,165,210)); E(82,5,12,24,(135,165,210)); E(0,-85,82,45,(35,45,60))
    E(-45,30,22,16,(140,165,222)); E(45,30,22,16,(140,165,222))
    for s in(-1,1):
        E(s*33,-18,24,17,(125,152,200)); E(s*33,-38,23,7,(45,55,75),180,360,int(5*u))
        m=np.zeros((H,W),np.uint8); cv2.ellipse(m,P(s*33,-14),(int(17*u),int(8*u)),0,0,360,255,-1); eye=im.copy()
        cv2.ellipse(eye,P(s*33,-14),(int(17*u),int(8*u)),0,0,360,(238,240,242),-1)
        c=P(s*33+gx*6.5,-14+gy*3.0); cv2.circle(eye,c,int(7.2*u),(70,95,120),-1,cv2.LINE_AA); cv2.circle(eye,c,int(3.3*u),(15,15,15),-1,cv2.LINE_AA)
        im[m>0]=eye[m>0]; E(s*33,-14,17,8,(60,70,95),180,360,int(2*u))
    pts=np.array([P(-7,-15),P(-13,28),P(0,36),P(13,28),P(7,-15)]); cv2.fillPoly(im,[pts],(142,170,216),cv2.LINE_AA)
    E(0,28,13,8,(130,158,205)); E(-7,32,4,2.5,(80,100,140)); E(7,32,4,2.5,(80,100,140))
    E(0,60,27,8,(110,110,185)); cv2.line(im,P(-27,60),P(27,60),(70,65,120),int(2*u),cv2.LINE_AA)
    im=cv2.GaussianBlur(im,(0,0),1.6*ss)
    M=cv2.getRotationMatrix2D((cx,cy),giro,1); im=cv2.warpAffine(im,M,(W,H),borderMode=cv2.BORDER_REPLICATE)
    return cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)

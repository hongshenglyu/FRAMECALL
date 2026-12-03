"""02A limited local frame extraction and camera-motion evidence."""
import importlib
import math
from statistics import median

import cv2
import numpy as np

a=importlib.import_module("v34-02a-track")
p,base,OUT=a.p,a.base,a.OUT


def read_frames(files):
    unique={p.key(f):f for f in files}
    cache={}
    for f in unique.values():
        got,image=next(base.decode([f]))
        cache[p.key(got)]=image
    return cache


def field():
    rows=base.read(OUT/"B-field-samples.json")
    imgs=read_frames([r["frame"] for r in rows])
    tiles=[]
    for i,r in enumerate(rows,1):
        frame=r["frame"]
        im=imgs[p.key(frame)]
        factor=375/im.shape[1]
        thumb=cv2.resize(im,None,fx=factor,fy=factor)
        for x,y in r["points"]:
            center=(round(x*factor),round(y*factor))
            cv2.circle(thumb,center,6,(20,30,245),2)
        cell=np.zeros((240,375,3),dtype=np.uint8)
        cell[25:25+thumb.shape[0]]=thumb
        cv2.putText(cell,f'{i} {r["clip"]} {r["label"]}',(6,18),0,.47,(255,255,255),1)
        tiles.append(cell)
    sheet=np.vstack([np.hstack(tiles[i:i+3]) for i in range(0,len(tiles),3)])
    cv2.imencode(".jpg",sheet)[1].tofile(OUT/"B-field-local.jpg")


def camera():
    clips={c["purpose"]:c for c in base.read(p.OUT/"clips.json")}
    results=[]
    signal=[]
    for path in sorted(OUT.glob("A-D*.json")):
        report=base.read(path)
        clip=path.stem.split("-",2)[2]
        group=path.stem.split("-")[1]
        selected={i["frame"] for i in report["failures"]}
        for k,frame in report["frames"].items():
            index=int(k)
            if not any(abs(index-target)<=2 for target in selected):continue
            stage=frame["stages"][0]
            pairs=[]
            for i,j in stage["assigned"]:
                x,y=stage["track"][i],stage["detection"][j]
                # Active predictions with an observation in the immediately preceding tracker frame.
                first=clips[clip]["frames"][0]["frameIndex"]
                if not x["active"] or x["state"]!=1 or x["last"]!=index-first:
                    continue
                a0,b0=x["box"],y["box"]
                pairs.append(((a0[0]+a0[2])/2,(b0[0]+b0[2]-a0[0]-a0[2])/2,
                              (b0[1]+b0[3]-a0[1]-a0[3])/2))
            xs=[t[0] for t in pairs]
            dx=median(t[1] for t in pairs) if pairs else 0
            dy=median(t[2] for t in pairs) if pairs else 0
            spread=max(xs)-min(xs) if xs else 0
            norm=math.hypot(dx,dy)
            agree=sum((x*dx+y*dy) >= .7*math.hypot(x,y)*norm and math.hypot(x,y)>0
                      for _,x,y in pairs)
            flags=len(pairs)>=5 and spread>=.25*clips[clip]["frames"][0]["width"] and norm>=3 and agree/len(pairs)>=.7
            if flags: signal.append((clip,index))
            results.append(dict(group=group,clip=clip,frame=index,n=len(pairs),dx=dx,dy=dy,xSpread=spread,
                                aligned=agree,screen=flags))
    # Include the D2 event-4 abrupt common dropout even if the residual screen lacks surviving pairs.
    targets=sorted(set(signal+[("74AA-design",4445)]))
    background=[]
    for clip,index in targets:
        frames=[f for f in clips[clip]["frames"] if index-1<=f["frameIndex"]<=index]
        assert len(frames)==2
        old,new=[v for _,v in base.decode(frames,contiguous=True)]
        panel=np.hstack([cv2.resize(im,(640,360)) for im in (old,new)])
        cv2.imencode(".jpg",panel)[1].tofile(OUT/f"A-background-{clip}-{index}.jpg")
        sift=cv2.SIFT_create(nfeatures=900)
        tables=[]
        for im in (old,new):
            gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
            h,w=gray.shape; mask=np.zeros_like(gray)
            mask[round(.12*h):round(.43*h),round(.06*w):round(.94*w)]=255
            tables.append(sift.detectAndCompute(gray,mask))
        (ka,da),(kb,db)=tables
        pairs=[] if da is None or db is None else [m for m,r in cv2.BFMatcher().knnMatch(da,db,k=2)
                                                    if m.distance<.7*r.distance]
        matrix,aligned=(None,None)
        full,full_aligned=(None,None)
        if len(pairs)>=6:
            x=np.float32([ka[m.queryIdx].pt for m in pairs]);y=np.float32([kb[m.trainIdx].pt for m in pairs])
            matrix,aligned=cv2.estimateAffinePartial2D(x,y,method=cv2.RANSAC,ransacReprojThreshold=3)
            full,full_aligned=cv2.estimateAffine2D(x,y,method=cv2.RANSAC,ransacReprojThreshold=3)
        background.append(dict(clip=clip,frame=index,matches=len(pairs),
                               inliers=0 if aligned is None else int(aligned.sum()),
                               transform=None if matrix is None else matrix.tolist(),
                               fullInliers=0 if full_aligned is None else int(full_aligned.sum()),
                               fullTransform=None if full is None else full.tolist()))
    base.write(OUT/"A-camera.json",dict(residuals=results,background=background))
    print("screen",signal,"background",background)


if __name__=="__main__":
    field()
    camera()

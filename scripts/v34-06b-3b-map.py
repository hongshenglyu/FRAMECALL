"""74AA static-background registration against the owner-approved panorama."""
import argparse
import hashlib
import importlib
from pathlib import Path

import av
import cv2 as cv
import numpy as np

v = importlib.import_module("v34-06b-3a-views")
OUT = v.base.STORE/"v34-06b-3b"
W, H = v.SIZE
CENTER = v.CENTER
SHIFT = np.array([[1,0,CENTER[0]],[0,1,CENTER[1]],[0,0,1]])
CHECKS = (305, 332, 743, 809, 1980, 2018, 2290, 3678, 3714, 4570, 4621, 5112)
STEP = 10


def pose(cur, fixed, focal, rotation):
    if len(cur)<24:
        return None
    m, keep = cv.findHomography(cur,fixed,cv.RANSAC,2.5)
    if m is None:
        return None
    good = keep.ravel()>0
    a,b = cur[good],fixed[good]
    if len(a)<24 or good.mean()<.55 or np.any(np.ptp(a,axis=0)<[150,75]):
        return None
    if cv.contourArea(cv.convexHull(a))<10000:
        return None
    k = np.diag([1/focal,1/focal,1]) @ np.linalg.inv(SHIFT) @ m @ SHIFT
    f = np.linalg.norm(k[:,2])/np.linalg.norm(k[:,:2],axis=0).mean()
    if not 260<=f<=2000:
        return None
    k[:,:2] *= f
    u,_,vt = np.linalg.svd(k)
    local = u@vt
    if np.linalg.det(local)<0:
        local = -local
    x = v.rays(a,f) @ local.T
    if min(x[:,2])<=0:
        return None
    error = np.linalg.norm(x[:,:2]/x[:,2:]*focal+CENTER-b,axis=1)
    p95 = float(np.percentile(error,95))
    if p95>4:
        return None
    return f, rotation@local, a, b, p95


class Scene:
    def __init__(self):
        self.plane = v.base.read(v.out/"74AA-roi-continuous-plane.json")
        self.identity = self.plane["identity"]
        receipt = v.out/"74AA-roi-templates.json"
        assert hashlib.sha256(receipt.read_bytes()).hexdigest()==self.plane["templateSha256"]
        assert self.identity==v.base.read(v.out.parent/"roi-config.json")["identity"]
        self.mask = cv.imdecode(np.frombuffer((v.out/self.plane["continuousMask"]).read_bytes(),np.uint8),0)
        self.focals = self.plane["referenceFocals"]
        self.rotations = np.array(self.plane["referenceRotations"])
        self.origin = np.array(self.plane["originRadians"])
        self.scale = self.plane["pixelsPerRadian"]

    def xy(self, points, f, r):
        x,y,z = (v.rays(np.atleast_2d(points),f) @ r.T).T
        az = np.arctan2(x,z)
        el = np.arctan2(y,np.hypot(x,z))
        return (np.column_stack((az,el))-self.origin)*self.scale

    def region(self, points, f, r):
        rays = v.rays(points,f) @ r.T
        for ray in rays:
            visible = False
            for ref, focal in zip(self.rotations,self.focals,strict=True):
                x,y,z = ray @ ref
                if z>0 and np.all(np.abs(np.array([x,y])/z*focal)<=CENTER):
                    visible = True
                    break
            if not visible:
                return "UNKNOWN"
        a = np.rint(self.xy(points,f,r)).astype(int)
        h,w = self.mask.shape
        count = sum(0<=x<w and 0<=y<h and self.mask[y,x]>0 for x,y in a)
        return ("OTHER_PLAY","BOUNDARY","NEAR_PLAY")[count]


class Mapper:
    def __init__(self, scene):
        self.scene = scene
        self.detector = cv.SIFT_create(2200,contrastThreshold=.018)
        self.mask = np.zeros((H,W),np.uint8)
        self.mask[54:248] = 255
        self.refs = [self.features(cv.cvtColor(im,cv.COLOR_BGR2GRAY)) for im in
                     v.source_images(scene.identity["partId"],scene.plane["referencePts"])]
        self.matcher = cv.BFMatcher()
        self.anchor = None
        self.preferred = 2

    def features(self, image):
        k,d = self.detector.detectAndCompute(image,self.mask)
        return np.float32([x.pt for x in k]),d

    def fit(self, idx, a, b):
        return pose(a,b,self.scene.focals[idx],self.scene.rotations[idx])

    def locate(self, gray, i):
        if self.anchor and i-self.anchor[0]<STEP:
            _,idx,old,a,b = self.anchor
            now,ok,_ = cv.calcOpticalFlowPyrLK(old,gray,a,None)
            back,found,_ = cv.calcOpticalFlowPyrLK(gray,old,now,None)
            keep = (ok.ravel()>0)&(found.ravel()>0)&(np.linalg.norm(a-back,axis=1)<1)
            keep &= (now[:,1]>=54)&(now[:,1]<248)
            fit = self.fit(idx,now[keep],b[keep])
            if fit:
                return fit, "TRACK"
        self.anchor = None
        p,d = self.features(gray)
        if d is None:
            return None, "NO_STATIC_FEATURES"
        for idx in (self.preferred,*(k for k in range(len(self.refs)) if k!=self.preferred)):
            q,e = self.refs[idx]
            pairs = [a for a,b in self.matcher.knnMatch(d,e,k=2) if a.distance<.72*b.distance]
            fit = self.fit(idx,p[[a.queryIdx for a in pairs]],q[[a.trainIdx for a in pairs]])
            if fit:
                self.preferred = idx
                self.anchor = (i,idx,gray,fit[2],fit[3])
                return fit, "DIRECT"
        return None, "INSUFFICIENT_STATIC_ALIGNMENT"


def image(frame):
    return frame.reformat(width=W,height=H,format="gray").to_ndarray()


def pilot(scene, mapper, pts, path, destination):
    from bisect import bisect_left
    rows, pictures = [], []
    for sec in CHECKS:
        i = bisect_left(pts,sec*90000)
        with av.open(str(path)) as video:
            stream = video.streams.video[0]
            video.seek(pts[i],stream=stream,backward=True)
            clip = (f for f in video.decode(stream) if f.pts is not None and f.pts>=pts[i])
            mapper.anchor = None
            for offset in range(12):
                frame = next(clip)
                assert frame.pts==pts[i+offset]
                fit,method = mapper.locate(image(frame),i+offset)
                rows.append(dict(pts=frame.pts,method=method,p95=fit[-1] if fit else None,
                                 support=len(fit[2]) if fit else 0,focal=fit[0] if fit else None,
                                 rotation=fit[1].tolist() if fit else None))
                if offset not in (0,6):
                    continue
                im = frame.reformat(width=W,height=H,format="bgr24").to_ndarray()
                if fit:
                    y,x = np.indices((H,W))
                    xy = scene.xy(np.column_stack((x.ravel(),y.ravel())),*fit[:2])
                    a = xy[:,0].reshape(H,W).astype(np.float32)
                    b = xy[:,1].reshape(H,W).astype(np.float32)
                    mask = cv.remap(scene.mask,a,b,cv.INTER_NEAREST)
                    cv.drawContours(im,cv.findContours(mask,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0],
                                    -1,(255,255,40),2)
                cv.putText(im,f"{sec}s + {offset}f {method}",(12,452),cv.FONT_HERSHEY_SIMPLEX,.65,(0,255,255),2)
                pictures.append(cv.resize(im,(560,315)))
    for k in range(0,len(pictures),8):
        mosaic = np.vstack([np.hstack(pictures[i:i+2]) for i in range(k,k+8,2)])
        (destination/f"pilot-{k//8+1}.jpg").write_bytes(cv.imencode(".jpg",mosaic)[1].tobytes())
    v.base.write(destination/"pilot.json",rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=OUT/"pilot-validation")
    a = p.parse_args()
    cv.setNumThreads(2)
    a.out.mkdir(parents=True)
    scene = Scene()
    mapper = Mapper(scene)
    index = v.base.STORE.parent/"annotations/full-match/frame-index"/(scene.identity["partId"]+".json")
    assert hashlib.sha256(index.read_bytes()).hexdigest()==scene.identity["indexSha256"]
    pts = v.base.read(index)["frames"]["pts"]
    path = v.base.source_path(scene.identity["partId"])
    pilot(scene,mapper,pts,path,a.out)


if __name__=="__main__":
    main()

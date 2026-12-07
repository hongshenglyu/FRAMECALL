"""Unfold the owner-drawn 74AA templates into a shared camera panorama."""
import importlib
from pathlib import Path
import hashlib
import json

import av
import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

base = importlib.import_module("v34-05a-2").base
out = base.STORE/"v34-06b-3a/owner-templates"
# Three reference angles are linked through two neighboring, overlapping original frames.
BRIDGES = (26100510, 177702423)
LINKS = ((0,4),(4,2),(1,5),(5,2),(3,0))
CENTER = np.array([419.5,235.5])
SIZE = (840,472)
GAP_SECTIONS = (450, 770)  # Interior columns on the left and middle templates in the 74AA panorama.


def source_images(part, positions):
    with av.open(str(base.source_path(part))) as source:
        stream=source.streams.video[0]
        for pts in positions:
            source.seek(pts,stream=stream,backward=True)
            frame=next(f for f in source.decode(stream) if f.pts>=pts)
            if frame.pts!=pts:
                raise ValueError(f"Expected PTS {pts}, decoded {frame.pts}")
            yield frame.reformat(width=SIZE[0],height=SIZE[1],format="bgr24").to_ndarray()


def correspondences(images):
    sift=cv2.SIFT_create(3500,contrastThreshold=.018)
    mask=np.zeros(images[0].shape[:2],np.uint8)
    mask[54:248]=255
    features=[sift.detectAndCompute(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),mask) for im in images]
    matcher=cv2.BFMatcher()
    for i,j in LINKS:
        a,d=features[i]
        b,e=features[j]
        pairs=[x for x,y in matcher.knnMatch(d,e,k=2) if x.distance<.72*y.distance]
        p=np.float32([a[x.queryIdx].pt for x in pairs])
        q=np.float32([b[x.trainIdx].pt for x in pairs])
        _,inliers=cv2.findHomography(p,q,cv2.USAC_MAGSAC,2.3)
        keep=inliers.ravel().astype(bool)
        if sum(keep)<25:
            raise ValueError(f"Insufficient static overlap for {i+1}/{j+1}")
        yield i,j,p[keep],q[keep]


def rays(points, focal):
    xyz=np.column_stack(((points-CENTER)/focal,np.ones(len(points))))
    return xyz/np.linalg.norm(xyz,axis=1)[:,None]


def calibrate(matches, count):
    initial = [None]*count
    initial[2]=Rotation.identity()
    for i,j,p,q in (matches[k] for k in (1,0,3,2,4)):
        relation,_=Rotation.align_vectors(rays(q,650),rays(p,650))
        initial[i]=initial[j]*relation

    def parameters(x):
        r=Rotation.from_rotvec(np.insert(x[:3*(count-1)].reshape(-1,3),2,0,axis=0))
        return r,np.exp(x[-count:])

    def residual(x):
        r,f=parameters(x)
        return np.concatenate([(r[i].apply(rays(p,f[i]))-r[j].apply(rays(q,f[j]))).ravel()*650
                               for i,j,p,q in matches])
    x=np.r_[np.delete([r.as_rotvec() for r in initial],2,axis=0).ravel(),np.full(count,np.log(650))]
    fit=least_squares(residual,x,loss="soft_l1",f_scale=1.5,max_nfev=150)
    errors=np.linalg.norm(residual(fit.x).reshape(-1,3),axis=1)
    print("Static alignment residual, median and P95 (reference pixels):",np.percentile(errors,[50,95]))
    if not fit.success or np.percentile(errors,95)>6:
        raise ValueError("Static references do not fit a common projection")
    return parameters(fit.x)


def directions(points, rotation, focal):
    x,y,z=rotation.apply(rays(points,focal)).T
    return np.column_stack((np.arctan2(x,z),np.arctan2(y,np.hypot(x,z))))


def connect_gap(mask):
    left, right = GAP_SECTIONS
    (left_top, left_bottom), (right_top, right_bottom) = [
        np.flatnonzero(mask[:, x])[[0, -1]] for x in (left, right)]
    bridge = np.array([[left, left_top], [right, right_top],
                       [right, right_bottom], [left, left_bottom]], np.int32)
    continuous = mask.copy()
    cv2.fillConvexPoly(continuous, bridge, 255)
    if cv2.connectedComponents(continuous)[0] != 2:
        raise ValueError("The 74AA gap must join the two regions")
    return continuous, bridge


def overlay(canvas, mask, outlines):
    result = canvas.copy()
    active = mask > 0
    result[active] = (canvas[active]*.65 + np.array([235, 240, 52])*.35).astype(np.uint8)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    cv2.drawContours(result, contours, -1, (240, 255, 95), 3)
    for i, line in enumerate(outlines, 1):
        point = tuple(line.mean(axis=0).astype(int))
        cv2.putText(result, str(i), point, cv2.FONT_HERSHEY_SIMPLEX, .85, (20, 20, 20), 5)
        cv2.putText(result, str(i), point, cv2.FONT_HERSHEY_SIMPLEX, .85, (255, 255, 255), 2)
    return result


def top_view():
    # Schematic only. This diagram has no mapping to source or surveyed field coordinates.
    image = np.full((366, 840, 3), (29, 34, 27), np.uint8)
    cv2.rectangle(image, (40, 26), (800, 310), (67, 104, 48), -1)
    cv2.rectangle(image, (62, 223), (778, 310), (158, 161, 54), -1)
    white = (232, 244, 236)
    cv2.rectangle(image, (40, 26), (800, 310), white, 2)
    cv2.line(image, (420, 26), (420, 310), white, 2)
    cv2.circle(image, (420, 168), 39, white, 2)
    cv2.rectangle(image, (62, 223), (778, 310), (240, 255, 95), 3)
    cv2.fillConvexPoly(image, np.array([[420, 327], [406, 349], [434, 349]], np.int32), white)
    return image


def render(images, templates, rs, fs):
    w,h=SIZE
    # Sample the projected edges so the union follows the curved edges of the unfolding.
    def project(poly, i):
        edge=np.concatenate([np.linspace(a,b,32,endpoint=False)
                             for a,b in zip(poly,np.roll(poly,-1,axis=0),strict=True)])
        return directions(edge,rs[i],fs[i])

    border=np.array([[0,0],[w-1,0],[w-1,h-1],[0,h-1]])
    bounds=np.concatenate([project(border,i) for i in range(4)])
    lo, hi=bounds.min(axis=0),bounds.max(axis=0)
    scale=620
    width,height=np.ceil((hi-lo)*scale).astype(int)+1
    y,x=np.indices((height,width),dtype=np.float32)
    az,el=x/scale+lo[0],y/scale+lo[1]
    world=np.stack((np.sin(az)*np.cos(el),np.sin(el),np.cos(az)*np.cos(el)),axis=-1)
    canvas=np.full((height,width,3),27,np.uint8)
    best=np.zeros((height,width),np.float32)
    union=np.zeros((height,width),np.uint8)
    lines=[]
    # Bridge views can supply backdrop pixels only. The original templates own the mask.
    for i,image in enumerate(images):
        local=rs[i].inv().apply(world.reshape(-1,3)).reshape(height,width,3)
        projected=local[:,:,:2]/np.maximum(local[:,:,2:],1e-5)*fs[i]+CENTER
        px,py=projected.astype(np.float32).transpose(2,0,1)
        weight=np.minimum.reduce([px,py,w-1-px,h-1-py])
        take=(local[:,:,2]>0)&(weight>best)
        if i>=len(templates):
            take &= best==0
        warped=cv2.remap(image,px,py,cv2.INTER_LINEAR)
        canvas[take]=warped[take]
        best[take]=weight[take]
    for i,t in enumerate(templates):
        line=np.round((project(np.array(t["near"])*[w-1,h-1],i)-lo)*scale).astype(np.int32)
        lines.append(line)
        cv2.fillPoly(union,[line],255)
    continuous, bridge = connect_gap(union)
    for name,data in (("74AA-roi-panorama.jpg",overlay(canvas,union,lines)),("74AA-roi-union.png",union),
                      ("74AA-roi-continuous.jpg",overlay(canvas,continuous,lines)),
                      ("74AA-roi-continuous.png",continuous),("74AA-roi-top-view.png",top_view())):
        ok,encoded=cv2.imencode(Path(name).suffix,data)
        if not ok:
            raise ValueError(f"Cannot encode {name}")
        (out/name).write_bytes(encoded.tobytes())
    return dict(size=[int(width),int(height)],originRadians=lo.tolist(),pixelsPerRadian=scale,
                mask="74AA-roi-union.png",outlines=[p.tolist() for p in lines],
                components=cv2.connectedComponents(union)[0]-1,
                continuousMask="74AA-roi-continuous.png",gapFill=bridge.tolist(),continuousComponents=1)


def main():
    receipt=out/"74AA-roi-templates.json"
    owner=base.read(receipt)
    templates=sorted(owner["templates"].values(),key=lambda t:t["reference"][0])
    positions=[t["reference"][0] for t in templates]+list(BRIDGES)
    images=list(source_images(owner["identity"]["partId"],positions))
    rotations,focals=calibrate(list(correspondences(images)),len(images))
    geometry=render(images,templates,rotations,focals)
    record = dict(schema="framecall.roi-panorama.v1",
        identity=owner["identity"],templateSha256=hashlib.sha256(receipt.read_bytes()).hexdigest(),
        referencePts=positions,referenceFocals=focals.tolist(),referenceRotations=rotations.as_matrix().tolist(),
        **geometry)
    (out/"74AA-roi-continuous-plane.json").write_text(json.dumps(record,indent=2,ensure_ascii=False),encoding="utf8")
    print(f"Original union components: {geometry['components']}, after gap fill: {geometry['continuousComponents']}")


if __name__=="__main__":
    main()

"""Rectangle compatibility and normalized four-point ROI geometry."""

EPS = 1e-10


def cross(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])


def on_edge(a,b,p):
    return (abs(cross(a,b,p))<=EPS and
            all(min(x,y)-EPS<=z<=max(x,y)+EPS for x,y,z in zip(a,b,p)))


def intersects(a,b,c,d):
    if any(on_edge(x,y,p) for x,y,p in ((a,b,c),(a,b,d),(c,d,a),(c,d,b))):
        return True
    return cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0


def valid_near(shape):
    if not isinstance(shape,list) or len(shape)!=4:
        return False
    unit=lambda v:type(v) in (int,float) and 0<=v<=1
    if all(unit(x) for x in shape):
        x,y,z,w=shape
        return x<z and y<w
    if not all(isinstance(p,list) and len(p)==2 and all(unit(x) for x in p) for p in shape):
        return False
    a,b,c,d=shape
    return (len(set(map(tuple,shape)))==4 and abs(cross(a,b,c)+cross(a,c,d))>EPS
            and not intersects(a,b,c,d) and not intersects(b,c,d,a))


def contains(shape, point):
    x,y=point
    if not isinstance(shape[0],list):
        a,b,c,d=shape
        return a<=x<=c and b<=y<=d
    inside=False
    for a,b in zip(shape,shape[1:]+shape[:1]):
        if on_edge(a,b,point):
            return True
        if (a[1]>y)!=(b[1]>y) and x<a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1]):
            inside=not inside
    return inside

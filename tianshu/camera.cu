// Primary-ray RGB and geometry buffers for COREX. Coordinates are USD world units.
#include <cuda_runtime.h>
#include <cmath>
#include <cstdio>

namespace {
struct Vec { float x, y, z; };
struct Triangle { Vec a, b, c, color_a, color_b, color_c; int instance; };
struct Node { Vec lo, hi; int first, count, right; };
struct Light { Vec position, radiance; };
struct Camera {
    Vec origin, right, up, forward, ambient;
    float tangent, near_clip, far_clip, meters;
};
static_assert(sizeof(Triangle) == 76 && sizeof(Node) == 36 && sizeof(Camera) == 76, "Unexpected COREX ABI");

__device__ Vec add(Vec a, Vec b) { return {a.x+b.x,a.y+b.y,a.z+b.z}; }
__device__ Vec sub(Vec a, Vec b) { return {a.x-b.x,a.y-b.y,a.z-b.z}; }
__device__ Vec mul(Vec a, float f) { return {a.x*f,a.y*f,a.z*f}; }
__device__ float dot(Vec a,Vec b) { return a.x*b.x+a.y*b.y+a.z*b.z; }
__device__ Vec cross(Vec a,Vec b) { return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x}; }
__device__ Vec unit(Vec a) { return mul(a,rsqrtf(fmaxf(dot(a,a),1.e-30f))); }
__device__ bool slab(float origin,float dir,float low,float high,float &near,float &far) {
    if (fabsf(dir)<1.e-15f) return origin>=low && origin<=high;
    float a=(low-origin)/dir,b=(high-origin)/dir;
    near=fmaxf(near,fminf(a,b)); far=fminf(far,fmaxf(a,b));
    return near<=far;
}
struct Hit { float t, u, v; int triangle; };
__device__ Hit trace(Vec o, Vec d, float near, float far, const Node *nodes, const Triangle *triangles) {
    Hit h={far,0,0,-1};
    int stack[40], top=1;
    stack[0]=0;
    while (top) {
        const Node &n=nodes[stack[--top]];
        float enter=near, exit=h.t;
        if (!slab(o.x,d.x,n.lo.x,n.hi.x,enter,exit) || !slab(o.y,d.y,n.lo.y,n.hi.y,enter,exit) ||
            !slab(o.z,d.z,n.lo.z,n.hi.z,enter,exit)) continue;
        if (!n.count) {
            stack[top++]=n.right; stack[top++]=n.first;
            continue;
        }
        for (int i=n.first;i<n.first+n.count;++i) {
            const Triangle &tri=triangles[i];
            Vec ab=sub(tri.b,tri.a), ac=sub(tri.c,tri.a), p=cross(d,ac);
            float det=dot(ab,p);
            if (fabsf(det)<1.e-12f) continue;
            Vec offset=sub(o,tri.a);
            float u=dot(offset,p)/det;
            if (u<0 || u>1) continue;
            Vec q=cross(offset,ab);
            float v=dot(d,q)/det, t=dot(ac,q)/det;
            if (v>=0 && u+v<=1 && t>=near && t<h.t) h={t,u,v,i};
        }
    }
    return h;
}
__device__ unsigned hash32(unsigned x) {
    x ^= x >> 16; x *= 0x7feb352du; x ^= x >> 15; x *= 0x846ca68bu; return x^(x>>16);
}
__device__ float unit_random(unsigned x) { return (hash32(x)>>8)*(1.0f/16777216.0f); }
__device__ Vec ray(Camera c,int x,int y,int size,float dx,float dy) {
    return add(c.forward,add(mul(c.right,((x+dx)*2/size-1)*c.tangent),
                             mul(c.up,(1-(y+dy)*2/size)*c.tangent)));
}
__global__ void render(Camera c,int size,int spp,unsigned seed,const Node *nodes,const Triangle *tris,
                       const Light *lights,int nlights, float *pixels, int *instances) {
    const int pixel=blockIdx.x*blockDim.x+threadIdx.x;
    if (pixel>=size*size) return;
    const int x=pixel%size,y=pixel/size;
    float *out=pixels+pixel*8;
    Vec rgb={0,0,0};
    for (int sample=0;sample<spp;++sample) {
        unsigned sequence=seed^(unsigned(pixel)*0x9e3779b9u+unsigned(sample)*0x85ebca6bu);
        const Vec d=ray(c,x,y,size,sample?unit_random(sequence):.5f,sample?unit_random(sequence+1):.5f);
        const Hit h=trace(c.origin,d,c.near_clip,c.far_clip,nodes,tris);
        Vec color={.025f,.03f,.04f}, normal={0,0,0};
        if (h.triangle>=0) {
            const Triangle &tri=tris[h.triangle];
            Vec position=add(c.origin,mul(d,h.t));
            normal=unit(cross(sub(tri.b,tri.a),sub(tri.c,tri.a)));
            if (dot(normal,d)>0) normal=mul(normal,-1);
            Vec light=c.ambient;
            for (int j=0;j<nlights;++j) {
                Vec toward=sub(lights[j].position,position);
                float dist2=fmaxf(dot(toward,toward),1.e-8f);
                float distance=sqrtf(dist2);
                Vec direction=mul(toward,1/distance);
                float cosine=fmaxf(dot(normal,direction),0.f);
                if (cosine>0 && trace(add(position,mul(normal,1.e-4f)),direction,1.e-4f,distance-1.e-4f,nodes,tris).triangle<0)
                    light=add(light,mul(lights[j].radiance,cosine/dist2));
            }
            Vec base=add(mul(tri.color_a,1-h.u-h.v),add(mul(tri.color_b,h.u),mul(tri.color_c,h.v)));
            color={base.x*light.x,base.y*light.y,base.z*light.z};
        }
        if (sample==0) {
            bool valid=h.triangle>=0;
            out[3]=valid ? h.t*c.meters : 0;
            out[4]=valid ? h.t*sqrtf(dot(d,d))*c.meters : 0;
            out[5]=normal.x; out[6]=normal.y; out[7]=normal.z;
            instances[pixel]=valid ? tris[h.triangle].instance : 0;
        }
        rgb=add(rgb,color);
    }
    rgb=mul(rgb,1.f/spp); out[0]=rgb.x; out[1]=rgb.y; out[2]=rgb.z;
}
struct Buffer {
    void *ptr=nullptr;
    ~Buffer() { if (ptr) cudaFree(ptr); }
    cudaError_t allocate(size_t bytes,const void *src=nullptr) {
        cudaError_t e=cudaMalloc(&ptr,bytes);
        if (e==cudaSuccess && src) e=cudaMemcpy(ptr,src,bytes,cudaMemcpyHostToDevice);
        return e;
    }
};
}

extern "C" const char *tianshu_render(int gpu,const Camera *c,int size,int spp,unsigned seed,
        const Triangle *tris,int ntris,const Node *nodes,int nnodes,const Light *lights,int nlights,
        float *out,int *ids,char *pci) {
    Buffer triangles,tree,lamps,image,labels;
    size_t n=size_t(size)*size;
#define CHECK(call) do { cudaError_t e=(call); if(e!=cudaSuccess) return cudaGetErrorString(e); } while(0)
    CHECK(cudaSetDevice(gpu));
    CHECK(cudaDeviceGetPCIBusId(pci,32,gpu));
    CHECK(triangles.allocate(sizeof(Triangle)*ntris,tris));
    CHECK(tree.allocate(sizeof(Node)*nnodes,nodes));
    if(nlights) { CHECK(lamps.allocate(sizeof(Light)*nlights,lights)); }
    CHECK(image.allocate(n*8*sizeof(float)));
    CHECK(labels.allocate(n*sizeof(int)));
    render<<<(n+127)/128,128>>>(*c,size,spp,seed,(const Node *)tree.ptr,(const Triangle *)triangles.ptr,
        (const Light *)lamps.ptr,nlights,(float *)image.ptr,(int *)labels.ptr);
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
    CHECK(cudaMemcpy(out,image.ptr,n*8*sizeof(float),cudaMemcpyDeviceToHost));
    CHECK(cudaMemcpy(ids,labels.ptr,n*sizeof(int),cudaMemcpyDeviceToHost));
    return nullptr;
}

namespace {
struct Body { float z, velocity, half_height; int dynamic; };
__global__ void step_independent(Body *bodies,int count,int steps,float dt,float gravity,int ground) {
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    if(i>=count || !bodies[i].dynamic) return;
    Body b=bodies[i];
    for(int t=0;t<steps;++t) {
        b.velocity-=gravity*dt;
        b.z+=b.velocity*dt;
        if(ground && b.z<=b.half_height) {
            b.z=b.half_height;
            b.velocity=fmaxf(0.f,b.velocity);
        }
    }
    bodies[i]=b;
}
}

extern "C" const char *tianshu_step(int gpu,Body *host,int count,int steps,float dt,float gravity,
                                    int ground,char *pci) {
    Buffer bodies;
    CHECK(cudaSetDevice(gpu));
    CHECK(cudaDeviceGetPCIBusId(pci,32,gpu));
    CHECK(bodies.allocate(sizeof(Body)*count,host));
    step_independent<<<(count+127)/128,128>>>((Body *)bodies.ptr,count,steps,dt,gravity,ground);
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
    CHECK(cudaMemcpy(host,bodies.ptr,sizeof(Body)*count,cudaMemcpyDeviceToHost));
    return nullptr;
}

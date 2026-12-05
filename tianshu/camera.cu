// Monte Carlo path tracing and primary-surface geometry buffers on COREX.
#include <cuda_runtime.h>
#include <cmath>
#include <cstdio>

namespace {
struct Vec { float x, y, z; };
struct Triangle { Vec a, b, c, color_a, color_b, color_c; int instance; Vec metallic, roughness; float uv[6]; int maps[2][3]; };
struct Node { Vec lo, hi; int first, count, right; };
struct Light { Vec position, radiance, edge_u, edge_v; float kind; };
struct Camera {
    Vec origin, right, up, forward, ambient;
    float tangent, near_clip, far_clip, meters;
};
static_assert(sizeof(Triangle) == 148 && sizeof(Node) == 36 && sizeof(Camera) == 76 && sizeof(Light) == 52, "Unexpected COREX ABI");

__device__ Vec add(Vec a, Vec b) { return {a.x+b.x,a.y+b.y,a.z+b.z}; }
__device__ Vec sub(Vec a, Vec b) { return {a.x-b.x,a.y-b.y,a.z-b.z}; }
__device__ Vec mul(Vec a, float f) { return {a.x*f,a.y*f,a.z*f}; }
__device__ float dot(Vec a,Vec b) { return a.x*b.x+a.y*b.y+a.z*b.z; }
__device__ Vec cross(Vec a,Vec b) { return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x}; }
__device__ Vec unit(Vec a) { return mul(a,rsqrtf(fmaxf(dot(a,a),1.e-30f))); }
__device__ Vec multiply(Vec a, Vec b) { return {a.x*b.x, a.y*b.y, a.z*b.z}; }

__device__ Vec direct_brdf(Vec base, float metal, float rough, Vec normal, Vec view, Vec light) {
    const float inv_pi=0.31830988618f;
    const Vec white={1,1,1};
    const Vec half_vector=unit(add(view,light));
    const float nv=fmaxf(dot(normal,view),1.e-5f), nl=fmaxf(dot(normal,light),1.e-5f);
    const float nh=fmaxf(dot(normal,half_vector),0.f), vh=fmaxf(dot(view,half_vector),0.f);
    // GGX with height-correlated Smith masking and Schlick Fresnel.
    const float alpha=fmaxf(rough*rough,0.0025f), a2=alpha*alpha;
    const float denom=nh*nh*(a2-1.f)+1.f;
    const float distribution=inv_pi*a2/(denom*denom);
    const float visibility=0.5f/(nl*sqrtf(nv*nv*(1.f-a2)+a2) + nv*sqrtf(nl*nl*(1.f-a2)+a2));
    const Vec f0=add(mul(white,0.04f*(1.f-metal)),mul(base,metal));
    const Vec fresnel=add(f0,mul(sub(white,f0),powf(1.f-vh,5.f)));
    const Vec diffuse=mul(multiply(sub(white,fresnel),base), inv_pi*(1.f-metal));
    return add(diffuse,mul(fresnel,distribution*visibility));
}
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
__device__ float next_random(unsigned &state) {
    state += 0x9e3779b9u;
    return unit_random(state);
}
__device__ Vec hemisphere(Vec n,float cos_theta,float phi) {
    const Vec axis=fabsf(n.z)<0.999f ? Vec{0,0,1} : Vec{1,0,0};
    Vec tangent=unit(cross(axis,n)),bitangent=cross(n,tangent);
    const float sin_theta=sqrtf(fmaxf(0.f,1-cos_theta*cos_theta));
    float s,c;
    sincosf(phi,&s,&c);
    return add(mul(n,cos_theta),add(mul(tangent,sin_theta*c),mul(bitangent,sin_theta*s)));
}
// Sample both terms of the same metallic/roughness BRDF used for direct lighting.
// The mixture PDF also accounts for specular samples from dielectric surfaces.
__device__ bool sample_surface(Vec base,float metal,float rough,Vec n,Vec view,
                               unsigned &state,Vec &direction,Vec &weight) {
    const float inv_pi=0.31830988618f;
    const float probability=0.25f+0.5f*metal;
    const float alpha=fmaxf(rough*rough,.0025f),a2=alpha*alpha;
    const float u=next_random(state),phi=6.28318530718f*next_random(state);
    if(next_random(state)<probability) {
        const Vec h=hemisphere(n,sqrtf((1-u)/(1+(a2-1)*u)),phi);
        const float vh=dot(view,h);
        if(vh<=0) return false;
        direction=unit(sub(mul(h,2*vh),view));
    } else {
        direction=hemisphere(n,sqrtf(1-u),phi);
    }
    const float nl=dot(n,direction);
    if(nl<=0) return false;
    const Vec h=unit(add(direction,view));
    const float nh=fmaxf(dot(n,h),0.f),vh=fmaxf(dot(view,h),1.e-8f);
    const float denom=nh*nh*(a2-1)+1;
    const float spec_pdf=a2*inv_pi*nh/(4*vh*denom*denom);
    const float mixture=(1-probability)*nl*inv_pi+probability*spec_pdf;
    weight=mul(direct_brdf(base,metal,rough,n,view,direction),nl/fmaxf(mixture,1.e-12f));
    return true;
}
__device__ Vec ray(Camera c,int x,int y,int size,float dx,float dy) {
    return add(c.forward,add(mul(c.right,((x+dx)*2/size-1)*c.tangent),
                             mul(c.up,(1-(y+dy)*2/size)*c.tangent)));
}
__device__ Vec sample_map(const uchar4 *pixels,const int *map,float u,float v,bool srgb) {
    float x=(u-floorf(u))*map[1]-.5f,y=(1.f-(v-floorf(v)))*map[2]-.5f;
    int ix=(int)floorf(x),iy=(int)floorf(y);
    float fx=x-ix,fy=y-iy; Vec result={0,0,0};
    for(int j=0;j<2;++j) for(int i=0;i<2;++i) {
        int col=(ix+i+map[1])%map[1],row=(iy+j+map[2])%map[2];
        uchar4 c=pixels[map[0]+row*map[1]+col]; float rgb[3]={c.x/255.f,c.y/255.f,c.z/255.f};
        if(srgb) for(int k=0;k<3;++k) rgb[k]=rgb[k]<=.04045f?rgb[k]/12.92f:powf((rgb[k]+.055f)/1.055f,2.4f);
        Vec color={rgb[0],rgb[1],rgb[2]};result=add(result,mul(color,(i?fx:1-fx)*(j?fy:1-fy)));
    }
    return result;
}
__global__ void render(Camera c,int size,int spp,int bounces,unsigned seed,const Node *nodes,const Triangle *tris,
                       const Light *lights,int nlights,const uchar4 *textures, float *pixels, int *instances) {
    const int pixel=blockIdx.x*blockDim.x+threadIdx.x;
    if (pixel>=size*size) return;
    const int x=pixel%size,y=pixel/size;
    float *out=pixels+pixel*8;
    Vec rgb={0,0,0};
    for (int sample=0;sample<spp;++sample) {
        unsigned sequence=seed^(unsigned(pixel)*0x9e3779b9u+unsigned(sample)*0x85ebca6bu);
        Vec d=ray(c,x,y,size,sample?unit_random(sequence):.5f,sample?unit_random(sequence+1):.5f);
        Vec origin=c.origin,throughput={1,1,1},color={0,0,0};
        for(int bounce=0;bounce<=bounces;++bounce) {
            const Hit h=trace(origin,d,bounce?1.e-4f:c.near_clip,bounce?1.e30f:c.far_clip,nodes,tris);
            if (h.triangle<0) {
                // The primary backplate is independent of the authored dome irradiance.
                Vec background=bounce ? c.ambient : Vec{.025f,.03f,.04f};
                color=add(color,multiply(throughput,background));
                if(!bounce && !sample) {
                    for(int i=3;i<8;++i) out[i]=0;
                    instances[pixel]=0;
                }
                break;
            }
            const Triangle &tri=tris[h.triangle];
            Vec position=add(origin,mul(d,h.t));
            Vec normal=unit(cross(sub(tri.b,tri.a),sub(tri.c,tri.a)));
            if (dot(normal,d)>0) normal=mul(normal,-1);
            if(!bounce && !sample) {
                out[3]=h.t*c.meters;
                out[4]=h.t*sqrtf(dot(d,d))*c.meters;
                out[5]=normal.x;out[6]=normal.y;out[7]=normal.z;
                instances[pixel]=tri.instance;
            }
            const Vec weights={1-h.u-h.v,h.u,h.v};
            Vec base=add(mul(tri.color_a,weights.x),add(mul(tri.color_b,weights.y),mul(tri.color_c,weights.z)));
            float metallic=dot(weights,tri.metallic), roughness=dot(weights,tri.roughness);
            if(tri.maps[0][0]>=0 || tri.maps[1][0]>=0) {
                float u=weights.x*tri.uv[0]+weights.y*tri.uv[2]+weights.z*tri.uv[4];
                float v=weights.x*tri.uv[1]+weights.y*tri.uv[3]+weights.z*tri.uv[5];
                if(tri.maps[0][0]>=0) base=multiply(base,sample_map(textures,tri.maps[0],u,v,true));
                if(tri.maps[1][0]>=0) {Vec orm=sample_map(textures,tri.maps[1],u,v,false); metallic*=orm.z;roughness*=orm.y;}
            }
            const Vec view=unit(mul(d,-1.f));
            Vec incoming={0,0,0};
            if(!bounces) incoming=mul(multiply(base,c.ambient),1.f-metallic);
            for (int j=0;j<nlights;++j) {
                const Light &lamp=lights[j];
                const bool distant=lamp.kind==1.f;
                Vec emitter=lamp.position;
                if(bounces && lamp.kind==2.f) {
                    const float u=next_random(sequence)-.5f;
                    const float v=next_random(sequence)-.5f;
                    emitter=add(emitter,add(mul(lamp.edge_u,u),mul(lamp.edge_v,v)));
                }
                Vec toward=distant ? emitter : sub(emitter,position);
                float dist2=fmaxf(dot(toward,toward),1.e-8f);
                float distance=sqrtf(dist2);
                Vec direction=mul(toward,1/distance);
                float cosine=fmaxf(dot(normal,direction),0.f);
                float end=distant ? 1.e30f : distance-1.e-4f;
                if(bounces && lamp.kind==2.f) {
                    // USD rectangles emit along local -Z; area is folded into radiance on the host.
                    cosine*=fmaxf(dot(unit(cross(lamp.edge_u,lamp.edge_v)),direction),0.f);
                }
                if(!bounces && lamp.kind==2.f) cosine*=0.31830988618f;
                if (cosine>0 && trace(add(position,mul(normal,1.e-4f)),direction,1.e-4f,end,nodes,tris).triangle<0) {
                    const Vec brdf=direct_brdf(base,metallic,roughness,normal,view,direction);
                    incoming=add(incoming,mul(multiply(brdf,lamp.radiance),cosine/(distant ? 1.f : dist2)));
                }
            }
            color=add(color,multiply(throughput,incoming));
            if(bounce==bounces) break;
            Vec weight;
            if(!sample_surface(base,metallic,roughness,normal,view,sequence,d,weight)) break;
            throughput=multiply(throughput,weight);
            if(bounce>=2) {
                const float survive=fminf(.95f,fmaxf(throughput.x,fmaxf(throughput.y,throughput.z)));
                if(next_random(sequence)>=survive) break;
                throughput=mul(throughput,1/survive);
            }
            origin=add(position,mul(normal,1.e-4f));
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

extern "C" const char *tianshu_render_v5(int gpu,const Camera *c,int size,int spp,int bounces,unsigned seed,
        const uchar4 *maps,int npixels,const Triangle *tris,int ntris,const Node *nodes,int nnodes,const Light *lights,int nlights,
        float *out,int *ids,char *pci) {
    Buffer triangles,tree,lamps,image,labels,textures;
    size_t n=size_t(size)*size;
#define CHECK(call) do { cudaError_t e=(call); if(e!=cudaSuccess) return cudaGetErrorString(e); } while(0)
    CHECK(cudaSetDevice(gpu));
    CHECK(cudaDeviceGetPCIBusId(pci,32,gpu));
    if(npixels) { CHECK(textures.allocate(sizeof(uchar4)*size_t(npixels),maps)); }
    CHECK(triangles.allocate(sizeof(Triangle)*ntris,tris));
    CHECK(tree.allocate(sizeof(Node)*nnodes,nodes));
    if(nlights) { CHECK(lamps.allocate(sizeof(Light)*nlights,lights)); }
    CHECK(image.allocate(n*8*sizeof(float)));
    CHECK(labels.allocate(n*sizeof(int)));
    render<<<(n+127)/128,128>>>(*c,size,spp,bounces,seed,(const Node *)tree.ptr,(const Triangle *)triangles.ptr,
        (const Light *)lamps.ptr,nlights,(const uchar4 *)textures.ptr,(float *)image.ptr,(int *)labels.ptr);
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
    CHECK(cudaMemcpy(out,image.ptr,n*8*sizeof(float),cudaMemcpyDeviceToHost));
    CHECK(cudaMemcpy(ids,labels.ptr,n*sizeof(int),cudaMemcpyDeviceToHost));
    return nullptr;
}

namespace {
struct Body { float z, velocity, half_height; int dynamic; };
__global__ void step_columns(Body *bodies,const int *order,const int *offsets,int columns,
                             int steps,float dt,float gravity,int ground) {
    const int column=blockIdx.x*blockDim.x+threadIdx.x;
    if(column>=columns) return;
    const int begin=offsets[column],end=offsets[column+1];
    for(int t=0;t<steps;++t) {
        bool has_surface=ground!=0;
        float surface=0.f,surface_velocity=0.f;
        for(int slot=begin;slot<end;++slot) {
            Body &body=bodies[order[slot]];
            if(body.dynamic) {
                body.velocity-=gravity*dt;
                body.z+=body.velocity*dt;
                if(has_surface && body.z-body.half_height <= surface) {
                    body.z=surface+body.half_height;
                    body.velocity=fmaxf(body.velocity,surface_velocity);
                }
            }
            surface=body.z+body.half_height;
            surface_velocity=body.velocity;
            has_surface=true;
        }
    }
}
}

extern "C" const char *tianshu_step_columns(int gpu,Body *host,int count,const int *order,const int *offsets,
                                           int columns,int steps,float dt,float gravity,int ground,char *pci) {
    Buffer bodies,indices,starts;
    CHECK(cudaSetDevice(gpu));
    CHECK(cudaDeviceGetPCIBusId(pci,32,gpu));
    CHECK(bodies.allocate(sizeof(Body)*count,host));
    CHECK(indices.allocate(sizeof(int)*count,order));
    CHECK(starts.allocate(sizeof(int)*(columns+1),offsets));
    step_columns<<<(columns+127)/128,128>>>((Body *)bodies.ptr,(const int *)indices.ptr,
        (const int *)starts.ptr,columns,steps,dt,gravity,ground);
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
    CHECK(cudaMemcpy(host,bodies.ptr,sizeof(Body)*count,cudaMemcpyDeviceToHost));
    return nullptr;
}

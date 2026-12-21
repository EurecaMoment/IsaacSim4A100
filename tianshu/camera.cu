// Monte Carlo path tracing and primary-surface geometry buffers on COREX.
#include <cuda_runtime.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <memory>
#include <new>

namespace {
struct Vec { float x, y, z; };
struct Triangle { Vec a, b, c, color_a, color_b, color_c; int instance; Vec metallic, roughness; float uv[6]; int maps[4][3]; Vec normal_a, normal_b, normal_c, emission; float opacity, opacity_add, alpha_cutoff, transmission, normal_scale; int normal_mode; float specular; int double_sided; };
extern "C" size_t tianshu_triangle_record_bytes() { return sizeof(Triangle); }
// On the host, the last field is the right child. The device copy holds the
// next node to consider after rejecting or finishing this subtree instead.
struct Node { Vec lo, hi; int first, count, next; };
struct Light { Vec position, radiance, edge_u, edge_v; float kind, casts_shadow, angle, env_offset, env_width, env_height; };
struct Camera {
    Vec origin, right, up, forward, ambient;
    float tangent, near_clip, far_clip, meters;
};
static_assert(sizeof(Triangle) == 252 && sizeof(Node) == 36 && sizeof(Camera) == 76 && sizeof(Light) == 72, "Unexpected COREX ABI");

using RenderProgress = void (*)(int, int);
using TileCheckpoint = int (*)(int);
thread_local RenderProgress render_progress = nullptr;
thread_local TileCheckpoint tile_checkpoint = nullptr;
thread_local int render_start_pixel = 0;
constexpr int render_tile_pixels = 32768;

__device__ Vec add(Vec a, Vec b) { return {a.x+b.x,a.y+b.y,a.z+b.z}; }
__device__ Vec sub(Vec a, Vec b) { return {a.x-b.x,a.y-b.y,a.z-b.z}; }
__device__ Vec mul(Vec a, float f) { return {a.x*f,a.y*f,a.z*f}; }
__device__ float dot(Vec a,Vec b) { return a.x*b.x+a.y*b.y+a.z*b.z; }
__device__ Vec cross(Vec a,Vec b) { return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x}; }
__device__ Vec unit(Vec a) { return mul(a,rsqrtf(fmaxf(dot(a,a),1.e-30f))); }
__device__ Vec multiply(Vec a, Vec b) { return {a.x*b.x, a.y*b.y, a.z*b.z}; }

__device__ Vec direct_brdf(Vec base, float metal, float rough, float specular, Vec normal, Vec view, Vec light) {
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
    const Vec f0=add(mul(white,0.08f*specular*(1.f-metal)),mul(base,metal));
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
struct RasterInput { int triangle; float depth, u, v; };
static_assert(sizeof(RasterInput) == 16, "Unexpected raster input ABI");
__device__ float sample_alpha(const uchar4 *pixels,const int *map,float u,float v);
__device__ float surface_opacity(const Triangle &tri,const uchar4 *textures,float u,float v) {
    float alpha=1.f;
    if(tri.maps[0][0]>=0) alpha=sample_alpha(textures,tri.maps[0],u,v);
    return fminf(fmaxf((alpha+tri.opacity_add)*tri.opacity,0.f),1.f);
}
__device__ Hit intersect_triangle(Vec o, Vec d, float near, float far, Vec a, Vec b, Vec c, int index) {
    const Vec ab=sub(b,a), ac=sub(c,a), p=cross(d,ac);
    const float det=dot(ab,p);
    if (fabsf(det)<1.e-12f) return {far,0,0,-1};
    const Vec offset=sub(o,a);
    const float u=dot(offset,p)/det;
    if (u<0 || u>1) return {far,0,0,-1};
    const Vec q=cross(offset,ab);
    const float v=dot(d,q)/det, t=dot(ac,q)/det;
    if (v<0 || u+v>1 || t<near || !(t<far)) return {far,0,0,-1};
    return {t,u,v,index};
}

template<bool stop_at_first_hit = false>
__device__ Hit trace(Vec o, Vec d, float near, float far, const Node *nodes, const Triangle *triangles,const uchar4 *textures) {
    Hit h={far,0,0,-1};
    for (int index=0; index>=0;) {
        const Node &n=nodes[index];
        index=n.next;
        float enter=near, exit=h.t;
        if (!slab(o.x,d.x,n.lo.x,n.hi.x,enter,exit) || !slab(o.y,d.y,n.lo.y,n.hi.y,enter,exit) ||
            !slab(o.z,d.z,n.lo.z,n.hi.z,enter,exit)) continue;
        if (!n.count) {
            index=n.first;
            continue;
        }
        for (int i=n.first;i<n.first+n.count;++i) {
            const Triangle &tri=triangles[i];
            if (!tri.double_sided && dot(cross(sub(tri.b,tri.a),sub(tri.c,tri.a)),d)>=0) continue;
            const Hit hit=intersect_triangle(o,d,near,h.t,tri.a,tri.b,tri.c,i);
            if (hit.triangle>=0) {
                const float u=hit.u, v=hit.v;
                if(tri.alpha_cutoff>0) {
                    const float tu=(1-u-v)*tri.uv[0]+u*tri.uv[2]+v*tri.uv[4];
                    const float tv=(1-u-v)*tri.uv[1]+u*tri.uv[3]+v*tri.uv[5];
                    if(surface_opacity(tri,textures,tu,tv)<tri.alpha_cutoff) continue;
                }
                h=hit;
                if (stop_at_first_hit) return h;
            }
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
__device__ bool sample_surface(Vec base,float metal,float rough,float specular,Vec n,Vec view,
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
    weight=mul(direct_brdf(base,metal,rough,specular,n,view,direction),nl/fmaxf(mixture,1.e-12f));
    return true;
}
__device__ Vec ray(Camera c,int x,int y,int size,float dx,float dy) {
    return add(c.forward,add(mul(c.right,((x+dx)*2/size-1)*c.tangent),
                             mul(c.up,(1-(y+dy)*2/size)*c.tangent)));
}
// Rasterize projected coverage with one thread per small triangle. Large
// footprints are queued for a cooperative pass, so room walls do not serialize
// a lane. The depth key retains the original triangle ID for exact PBR lookup.
struct ScreenTriangle { int face, left, right, top, bottom; };

__device__ void raster_pixel(Camera camera,int size,const Triangle *triangles,int face,
                             int x,int y,unsigned long long *winner) {
    const Triangle &triangle=triangles[face];
    const Vec direction=ray(camera,x,y,size,.5f,.5f);
    if (!triangle.double_sided && dot(cross(sub(triangle.b,triangle.a),sub(triangle.c,triangle.a)),direction)>=0) return;
    const Hit hit=intersect_triangle(camera.origin,direction,
        camera.near_clip,camera.far_clip,triangle.a,triangle.b,triangle.c,face);
    if (hit.triangle<0) return;
    const unsigned long long key=(static_cast<unsigned long long>(__float_as_uint(hit.t))<<32)
        | static_cast<unsigned>(face);
    auto *target=winner+size_t(y)*size+x;
    unsigned long long previous=atomicCAS(target,~0ull,key);
    while (key<previous && previous!=~0ull) {
        const auto observed=atomicCAS(target,previous,key);
        if (observed==previous) break;
        previous=observed;
    }
}

__device__ float positive_plane_support(Vec lo, Vec hi, Vec axis) {
    const Vec corner={axis.x<0 ? lo.x : hi.x,axis.y<0 ? lo.y : hi.y,axis.z<0 ? lo.z : hi.z};
    return dot(corner,axis);
}

__device__ bool within_camera_frustum(Camera camera, const Node &bounds) {
    const Vec lo=sub(bounds.lo,camera.origin), hi=sub(bounds.hi,camera.origin);
    const float extent=fmaxf(fabsf(lo.x),fabsf(hi.x))+fmaxf(fabsf(lo.y),fabsf(hi.y))
                      +fmaxf(fabsf(lo.z),fabsf(hi.z));
    // Keep projected boundary triangles and allow for rounding in the plane tests.
    const float padding=1.e-4f*(1.f+extent)*fmaxf(1.f,camera.tangent);
    if (positive_plane_support(lo,hi,camera.forward)<camera.near_clip-padding ||
        positive_plane_support(lo,hi,mul(camera.forward,-1.f))< -camera.far_clip-padding)
        return false;
    const Vec side=mul(camera.forward,camera.tangent);
    return positive_plane_support(lo,hi,add(side,camera.right))>= -padding &&
           positive_plane_support(lo,hi,sub(side,camera.right))>= -padding &&
           positive_plane_support(lo,hi,add(side,camera.up))>= -padding &&
           positive_plane_support(lo,hi,sub(side,camera.up))>= -padding;
}

__device__ void project_triangle(Camera camera,int size,const Triangle *triangles,int face,
                                 unsigned long long *winner,ScreenTriangle *large,int *large_count) {
    const Triangle &triangle=triangles[face];
    const Vec vertices[]{triangle.a,triangle.b,triangle.c};
    Vec points[4];
    float depths[3];
    int inside=0, behind_far=0;
    for (int i=0;i<3;++i) {
        depths[i]=dot(sub(vertices[i],camera.origin),camera.forward);
        inside+=depths[i]>=camera.near_clip;
        behind_far+=depths[i]>=camera.far_clip;
    }
    if (!inside || behind_far==3) return;
    int length=0;
    for (int i=0;i<3;++i) {
        const int j=(i+1)%3;
        const bool current=depths[i]>=camera.near_clip, next=depths[j]>=camera.near_clip;
        if (current) points[length++]=vertices[i];
        if (current!=next) {
            const float t=(camera.near_clip-depths[i])/(depths[j]-depths[i]);
            points[length++]=add(vertices[i],mul(sub(vertices[j],vertices[i]),t));
        }
    }
    float left=INFINITY,right=-INFINITY,top=INFINITY,bottom=-INFINITY;
    for (int i=0;i<length;++i) {
        const Vec p=sub(points[i],camera.origin);
        const float scale=.5f*size/(fmaxf(dot(p,camera.forward),camera.near_clip)*camera.tangent);
        const float x=.5f*size+dot(p,camera.right)*scale-.5f;
        const float y=.5f*size-dot(p,camera.up)*scale-.5f;
        left=fminf(left,x); right=fmaxf(right,x);
        top=fminf(top,y); bottom=fmaxf(bottom,y);
    }
    constexpr float tolerance=.002f;
    if (left>size-1.f+tolerance || right<-tolerance || top>size-1.f+tolerance || bottom<-tolerance) return;
    const ScreenTriangle bounds{face,
        int(ceilf(fmaxf(left-tolerance,0.f))),int(floorf(fminf(right+tolerance,size-1.f))),
        int(ceilf(fmaxf(top-tolerance,0.f))),int(floorf(fminf(bottom+tolerance,size-1.f)))};
    if (bounds.left>bounds.right || bounds.top>bounds.bottom) return;
    const int width=bounds.right-bounds.left+1, height=bounds.bottom-bounds.top+1;
    if (width*height>32) {
        large[atomicAdd(large_count,1)]=bounds;
        return;
    }
    for (int y=bounds.top;y<=bounds.bottom;++y)
        for (int x=bounds.left;x<=bounds.right;++x)
            raster_pixel(camera,size,triangles,face,x,y,winner);
}

__global__ void project_visible_groups(Camera camera,int size,const Triangle *triangles,
        const Node *tree,int faces,int groups,int first_group,unsigned long long *winner,
        ScreenTriangle *large,int *large_count) {
    const int group=first_group+blockIdx.x;
    __shared__ bool visible;
    if (threadIdx.x==0)
        visible=within_camera_frustum(camera,tree[groups-1+group]);
    __syncthreads();
    if (!visible) return;
    const int start=size_t(group)*faces/groups;
    const int end=size_t(group+1)*faces/groups;
    for (int face=start+threadIdx.x;face<end;face+=blockDim.x)
        project_triangle(camera,size,triangles,face,winner,large,large_count);
}

__global__ void raster_large_triangles(Camera camera,int size,const Triangle *triangles,const ScreenTriangle *large,
                                       const int *large_count,unsigned long long *winner) {
    for (int i=blockIdx.x;i<*large_count;i+=gridDim.x) {
        const ScreenTriangle tri=large[i];
        const int width=tri.right-tri.left+1, height=tri.bottom-tri.top+1;
        for (int pixel=threadIdx.x;pixel<width*height;pixel+=blockDim.x)
            raster_pixel(camera,size,triangles,tri.face,tri.left+pixel%width,tri.top+pixel/width,winner);
    }
}

__global__ void write_raster_fragments(Camera camera,int size,const Triangle *triangles,
                                       const unsigned long long *winner,RasterInput *fragments) {
    const int pixel=blockDim.x*blockIdx.x+threadIdx.x;
    if (pixel>=size*size) return;
    const unsigned long long key=winner[pixel];
    if (key==~0ull) {
        fragments[pixel]={-1,camera.far_clip,0.f,0.f};
        return;
    }
    const int face=static_cast<unsigned>(key);
    const Triangle &triangle=triangles[face];
    const auto hit=intersect_triangle(camera.origin,ray(camera,pixel%size,pixel/size,size,.5f,.5f),
        camera.near_clip,camera.far_clip,triangle.a,triangle.b,triangle.c,face);
    fragments[pixel]={hit.triangle,hit.t,hit.u,hit.v};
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
__device__ float sample_alpha(const uchar4 *pixels,const int *map,float u,float v) {
    const float x=(u-floorf(u))*map[1]-.5f,y=(1.f-(v-floorf(v)))*map[2]-.5f;
    const int ix=(int)floorf(x),iy=(int)floorf(y);
    const float fx=x-ix,fy=y-iy;
    float result=0;
    for(int j=0;j<2;++j) for(int i=0;i<2;++i) {
        const int col=(ix+i+map[1])%map[1],row=(iy+j+map[2])%map[2];
        result+=pixels[map[0]+row*map[1]+col].w/255.f*(i?fx:1-fx)*(j?fy:1-fy);
    }
    return result;
}
__device__ Vec mapped_normal(const Triangle &tri,const uchar4 *textures,float u,float v,Vec normal) {
    if(tri.maps[2][0]<0) return normal;
    Vec sample=sample_map(textures,tri.maps[2],u,v,false);
    float x=(2*sample.x-1)*tri.normal_scale,y=(2*sample.y-1)*tri.normal_scale;
    float z=tri.normal_mode==2 ? sqrtf(fmaxf(1-x*x-y*y,0.f)) : 2*sample.z-1;
    if(tri.normal_mode==2) y=-y;
    const Vec edge1=sub(tri.b,tri.a),edge2=sub(tri.c,tri.a);
    const float du1=tri.uv[2]-tri.uv[0],dv1=tri.uv[3]-tri.uv[1];
    const float du2=tri.uv[4]-tri.uv[0],dv2=tri.uv[5]-tri.uv[1];
    const float determinant=du1*dv2-dv1*du2;
    if(fabsf(determinant)<1.e-12f) return normal;
    Vec tangent=mul(sub(mul(edge1,dv2),mul(edge2,dv1)),1.f/determinant);
    tangent=unit(sub(tangent,mul(normal,dot(normal,tangent))));
    const Vec raw_bitangent=mul(sub(mul(edge2,du1),mul(edge1,du2)),1.f/determinant);
    Vec bitangent=cross(normal,tangent);
    if(dot(bitangent,raw_bitangent)<0) bitangent=mul(bitangent,-1);
    return unit(add(mul(tangent,x),add(mul(bitangent,y),mul(normal,z))));
}
__device__ float shadow_transmission(Vec origin,Vec direction,float distance,const Node *nodes,
                                      const Triangle *tris,const uchar4 *textures,bool opaque_shadows) {
    if (opaque_shadows)
        return trace<true>(origin,direction,1.e-4f,distance,nodes,tris,textures).triangle<0 ? 1.f : 0.f;
    float visibility=1;
    for(int layer=0;layer<64;++layer) {
        const Hit h=trace(origin,direction,1.e-4f,distance,nodes,tris,textures);
        if(h.triangle<0) return visibility;
        const Triangle &tri=tris[h.triangle];
        if(tri.transmission<=0) return 0;
        const float u=(1-h.u-h.v)*tri.uv[0]+h.u*tri.uv[2]+h.v*tri.uv[4];
        const float v=(1-h.u-h.v)*tri.uv[1]+h.u*tri.uv[3]+h.v*tri.uv[5];
        visibility*=1-surface_opacity(tri,textures,u,v);
        if(visibility<1.e-6f) return 0;
        origin=add(origin,mul(direction,h.t+1.e-4f));
        distance-=h.t+1.e-4f;
        if(distance<=0) return visibility;
    }
    return 0;
}
__device__ Vec sample_environment(const Light &lamp,const float4 *pixels,Vec direction) {
    direction=unit(direction);
    const Vec local={dot(direction,lamp.position),dot(direction,lamp.edge_u),dot(direction,lamp.edge_v)};
    const int width=int(lamp.env_width),height=int(lamp.env_height),offset=int(lamp.env_offset);
    const float x=(.5f-atan2f(local.x,local.z)*.15915494309f)*(width-1);
    const float y=acosf(fminf(1.f,fmaxf(-1.f,local.y)))*.31830988618f*(height-1);
    const int ix=int(floorf(x)),iy=int(floorf(y));
    const float fx=x-ix,fy=y-iy;
    Vec result={0,0,0};
    for(int j=0;j<2;++j) for(int i=0;i<2;++i) {
        const int col=(ix+i+width)%width,row=min(max(iy+j,0),height-1);
        const float4 pixel=pixels[offset+row*width+col];
        const Vec value={pixel.x,pixel.y,pixel.z};
        result=add(result,mul(value,(i?fx:1-fx)*(j?fy:1-fy)));
    }
    return multiply(result,lamp.radiance);
}
__device__ Vec environment_radiance(const Camera &c,const Light *lights,int count,const float4 *pixels,Vec direction,bool primary) {
    Vec result=primary ? Vec{.025f,.03f,.04f} : c.ambient;
    bool found=false;
    for(int j=0;j<count;++j) {
        if(lights[j].kind!=3.f) continue;
        if(primary && !found) result=c.ambient;
        found=true;
        result=add(result,sample_environment(lights[j],pixels,direction));
    }
    return result;
}
// A single finite-light sample is shared by shading and its visibility query.
// Stratified samples resolve rectangular and angular sun penumbras.
__device__ int hybrid_light_samples(const Light &lamp) {
    return lamp.kind==2.f || (lamp.kind==1.f && lamp.angle>0) ? 16 : 1;
}
__device__ Vec hybrid_light_direction(const Light &lamp,Vec position,int sample,float &distance,int samples) {
    Vec emitter=lamp.position;
    if(lamp.kind==2.f) {
        const int columns=samples==16 ? 4 : 2;
        const float u=(sample%columns+.5f)/columns-.5f;
        const float v=(sample/columns+.5f)/columns-.5f;
        emitter=add(emitter,add(mul(lamp.edge_u,u),mul(lamp.edge_v,v)));
    }
    Vec direction=lamp.kind==1.f ? emitter : sub(emitter,position);
    distance=sqrtf(fmaxf(dot(direction,direction),1.e-8f));
    direction=mul(direction,1.f/distance);
    if(lamp.kind==1.f && lamp.angle>0) {
        const float cosine=1.f-((sample+.5f)/samples)*(1.f-cosf(lamp.angle));
        direction=hemisphere(direction,cosine,sample*2.39996323f);
    }
    return direction;
}

// One secondary surface evaluation supplies local color transfer and visible
// geometry in metallic reflections, with no recursive path expansion.
__device__ Vec hybrid_incident(const Camera &camera,const Light *lights,int count,
        const float4 *pixels,Vec origin,Vec direction,const Node *nodes,
        const Triangle *triangles,const uchar4 *textures,bool opaque,int quadrature_index) {
    const Hit hit=trace(origin,direction,1.e-4f,1.e30f,nodes,triangles,textures);
    if(hit.triangle<0) return environment_radiance(camera,lights,count,pixels,direction,false);
    const Triangle &tri=triangles[hit.triangle];
    const float w=1.f-hit.u-hit.v;
    const float u=w*tri.uv[0]+hit.u*tri.uv[2]+hit.v*tri.uv[4];
    const float v=w*tri.uv[1]+hit.u*tri.uv[3]+hit.v*tri.uv[5];
    Vec base=add(mul(tri.color_a,w),add(mul(tri.color_b,hit.u),mul(tri.color_c,hit.v)));
    float metal=w*tri.metallic.x+hit.u*tri.metallic.y+hit.v*tri.metallic.z;
    float rough=w*tri.roughness.x+hit.u*tri.roughness.y+hit.v*tri.roughness.z;
    if(tri.maps[0][0]>=0) base=multiply(base,sample_map(textures,tri.maps[0],u,v,true));
    if(tri.maps[1][0]>=0) {
        const Vec orm=sample_map(textures,tri.maps[1],u,v,false);
        metal*=orm.z;rough*=orm.y;
    }
    Vec normal=unit(cross(sub(tri.b,tri.a),sub(tri.c,tri.a)));
    if(dot(normal,direction)>0) normal=mul(normal,-1.f);
    Vec smooth=add(mul(tri.normal_a,w),add(mul(tri.normal_b,hit.u),mul(tri.normal_c,hit.v)));
    if(dot(smooth,smooth)>1.e-16f) {
        smooth=unit(smooth);
        if(dot(smooth,normal)<0) smooth=mul(smooth,-1.f);
        normal=smooth;
    }
    normal=mapped_normal(tri,textures,u,v,normal);
    if(dot(normal,direction)>0) normal=mul(normal,-1.f);
    const Vec position=add(origin,mul(direction,hit.t));
    const Vec view=mul(direction,-1.f);
    Vec emission=tri.emission;
    if(tri.maps[3][0]>=0) emission=multiply(emission,sample_map(textures,tri.maps[3],u,v,false));
    Vec result=mul(emission,.31830988618f);
    // Distribute one secondary environment sample over the primary 64-point
    // quadrature, mixing cosine and GGX proposals. Evaluate the full BRDF so
    // metallic secondary hits retain their environment reflection.
    const int secondary_index=(quadrature_index*37)%64;
    const float sample_u=(secondary_index%32+.5f)/32.f;
    const float phi=quadrature_index*2.39996323f;
    const float alpha=fmaxf(.0025f,rough*rough),a2=alpha*alpha;
    Vec bounce;
    bool valid=true;
    if(secondary_index>=32) {
        const Vec half=hemisphere(normal,sqrtf((1.f-sample_u)/(1.f+(a2-1.f)*sample_u)),phi);
        const float vh=dot(view,half);
        valid=vh>0;
        bounce=unit(sub(mul(half,2.f*vh),view));
    } else bounce=hemisphere(normal,sqrtf(1.f-sample_u),phi);
    const float cosine=dot(normal,bounce);
    if(valid && cosine>0) {
        const Hit blocker=trace(add(position,mul(normal,1.e-4f)),bounce,1.e-4f,1.e30f,
                                nodes,triangles,textures);
        if(blocker.triangle<0) {
            const Vec half=unit(add(view,bounce));
            const float nh=fmaxf(dot(normal,half),0.f),vh=fmaxf(dot(view,half),1.e-8f);
            const float denominator=nh*nh*(a2-1.f)+1.f;
            const float spec_pdf=a2*.31830988618f*nh/(4.f*vh*denominator*denominator);
            const float mixture=.5f*(cosine*.31830988618f+spec_pdf);
            const Vec incoming=environment_radiance(camera,lights,count,pixels,bounce,false);
            const Vec brdf=direct_brdf(base,metal,rough,tri.specular,normal,view,bounce);
            result=add(result,mul(multiply(brdf,incoming),cosine/fmaxf(mixture,1.e-12f)));
        }
    }
    for(int j=0;j<count;++j) {
        const Light &lamp=lights[j];
        if(lamp.kind==3.f) continue;
        const int emitter_samples=hybrid_light_samples(lamp);
        const int sample=emitter_samples>1 ? (quadrature_index*5+3)%emitter_samples : 0;
        {
            float distance;
            const Vec toward=hybrid_light_direction(lamp,position,sample,distance,emitter_samples);
            const float cosine=fmaxf(dot(normal,toward),0.f);
            const float emitter_cosine=lamp.kind==2.f
                ? fmaxf(dot(unit(cross(lamp.edge_u,lamp.edge_v)),toward),0.f) : 1.f;
            if(cosine<=0 || emitter_cosine<=0) continue;
            const float visibility=lamp.casts_shadow ? shadow_transmission(add(position,mul(normal,1.e-4f)),
                toward,lamp.kind==1.f ? 1.e30f : distance-1.e-4f,nodes,triangles,textures,opaque) : 1.f;
            const Vec brdf=direct_brdf(base,metal,rough,tri.specular,normal,view,toward);
            const float geometry=cosine*emitter_cosine*visibility/
                (lamp.kind==1.f ? 1.f : distance*distance);
            result=add(result,mul(multiply(brdf,lamp.radiance),geometry));
        }
    }
    return result;
}

__device__ Vec hybrid_environment(const Camera &camera,const Light *lights,int count,
        const float4 *pixels,Vec base,float metal,float rough,float specular,Vec normal,Vec view,
        Vec position,const Node *nodes,const Triangle *triangles,const uchar4 *textures,bool opaque) {
    const float alpha=fmaxf(.0025f,rough*rough),a2=alpha*alpha;
    const Vec origin=add(position,mul(normal,1.e-4f));
    Vec result={0,0,0};
    // Deterministic paired diffuse/GGX quadrature keeps previews stable across
    // workers and seeds, and applies the same BRDF as direct/path illumination.
    constexpr int environment_samples=32;
    for(int k=0;k<environment_samples;++k) {
        const float u=(k+.5f)/environment_samples,phi=k*2.39996323f;
        for(int component=0;component<2;++component) {
            Vec direction;
            if(component) {
                const Vec half=hemisphere(normal,sqrtf((1.f-u)/(1.f+(a2-1.f)*u)),phi);
                const float vh=dot(view,half);
                if(vh<=0) continue;
                direction=unit(sub(mul(half,2.f*vh),view));
            } else direction=hemisphere(normal,sqrtf(1.f-u),phi);
            const float nl=dot(normal,direction);
            if(nl<=0) continue;
            const Vec half=unit(add(view,direction));
            const float nh=fmaxf(dot(normal,half),0.f),vh=fmaxf(dot(view,half),1.e-8f);
            const float denominator=nh*nh*(a2-1.f)+1.f;
            const float spec_pdf=a2*.31830988618f*nh/(4.f*vh*denominator*denominator);
            const float mixture=.5f*(nl*.31830988618f+spec_pdf);
            const Vec incoming=hybrid_incident(camera,lights,count,pixels,origin,direction,nodes,triangles,textures,opaque,2*k+component);
            result=add(result,mul(multiply(direct_brdf(base,metal,rough,specular,normal,view,direction),incoming),
                nl/(2.f*environment_samples*fmaxf(mixture,1.e-12f))));
        }
    }
    return result;
}
constexpr int shadow_stride=4;
constexpr int shadow_sample_count=16;

// Keep every emitter sample separate so visibility and BRDF/geometry weights pair.
__global__ void sample_hybrid_shadows(Camera camera,int size,const RasterInput *primary,
        const Node *nodes,const Triangle *triangles,const Light *lights,int nlights,
        const uchar4 *textures,bool opaque,float *shadow) {
    const int width=(size+shadow_stride-1)/shadow_stride;
    const int index=blockDim.x*blockIdx.x+threadIdx.x;
    const int light_index=index/(width*width);
    if(light_index>=nlights) return;
    for(int sample=0;sample<shadow_sample_count;++sample) shadow[index*shadow_sample_count+sample]=-1.f;
    const int x=min((index%width)*shadow_stride+shadow_stride/2,size-1);
    const int y=min((index/width%width)*shadow_stride+shadow_stride/2,size-1);
    const RasterInput hit=primary[y*size+x];
    const Light &lamp=lights[light_index];
    if(hit.triangle<0 || lamp.kind==3.f || !lamp.casts_shadow) return;
    const Vec camera_direction=ray(camera,x,y,size,.5f,.5f);
    const Triangle &triangle=triangles[hit.triangle];
    Vec normal=unit(cross(sub(triangle.b,triangle.a),sub(triangle.c,triangle.a)));
    if(dot(normal,camera_direction)>0) normal=mul(normal,-1.f);
    const Vec position=add(camera.origin,mul(camera_direction,hit.depth));
    for(int sample=0;sample<hybrid_light_samples(lamp);++sample) {
        float distance;
        const Vec toward=hybrid_light_direction(lamp,position,sample,distance,hybrid_light_samples(lamp));
        shadow[index*shadow_sample_count+sample]=shadow_transmission(add(position,mul(normal,1.e-4f)),toward,
            lamp.kind==1.f ? 1.e30f : distance-1.e-4f,nodes,triangles,textures,opaque);
    }
}

__device__ float hybrid_shadow(int x,int y,int size,int light_index,int light_sample,const RasterInput *primary,
        const Triangle *triangles,const float *shadow,const Triangle &triangle,float depth) {
    const int width=(size+shadow_stride-1)/shadow_stride;
    const float fx=(x-shadow_stride/2.f)/shadow_stride, fy=(y-shadow_stride/2.f)/shadow_stride;
    const int base_x=int(floorf(fx)), base_y=int(floorf(fy));
    float visibility=0.f, total=0.f;
    for (int dy=0;dy<2;++dy) for (int dx=0;dx<2;++dx) {
        const int grid_x=base_x+dx,grid_y=base_y+dy;
        if (grid_x<0 || grid_x>=width || grid_y<0 || grid_y>=width) continue;
        const int sample_x=min(grid_x*shadow_stride+shadow_stride/2,size-1);
        const int sample_y=min(grid_y*shadow_stride+shadow_stride/2,size-1);
        const float value=shadow[((light_index*width+grid_y)*width+grid_x)*shadow_sample_count+light_sample];
        const RasterInput hit=primary[sample_y*size+sample_x];
        if (value<0 || hit.triangle<0 || triangles[hit.triangle].instance!=triangle.instance ||
            fabsf(hit.depth-depth)>fmaxf(.002f,depth*.015f)) continue;
        const float weight=(1.f-fabsf(fx-grid_x))*(1.f-fabsf(fy-grid_y));
        visibility+=weight*value;
        total+=weight;
    }
    return total>0 ? visibility/total : -1.f;
}

__global__ void render(Camera c,int size,int spp,int bounces,unsigned seed,
                       int first_pixel,int pixel_count,int first_sample,int sample_end,const Node *nodes,const Triangle *tris,
                       const Light *lights,int nlights,const uchar4 *textures,const float4 *environments,
                       bool opaque_shadows,float *pixels,int *instances,const RasterInput *primary,const float *shadow) {
    const int index=blockIdx.x*blockDim.x+threadIdx.x;
    if (index>=pixel_count) return;
    const int pixel=first_pixel+index;
    const int x=pixel%size,y=pixel/size;
    float *out=pixels+pixel*8;
    Vec rgb=first_sample ? Vec{out[0],out[1],out[2]} : Vec{0,0,0};
    for (int sample=first_sample;sample<sample_end;++sample) {
        unsigned sequence=seed^(unsigned(pixel)*0x9e3779b9u+unsigned(sample)*0x85ebca6bu);
        Vec d=ray(c,x,y,size,sample?unit_random(sequence):.5f,sample?unit_random(sequence+1):.5f);
        Vec origin=c.origin,throughput={1,1,1},color={0,0,0};
        int transparent_layers=0;
        for(int bounce=0;bounce<=bounces;++bounce) {
            // RGB can see through a blend surface. The annotation is the first
            // camera-visible surface and its depth is measured from the camera.
            const bool record_primary = !bounce && !sample && !transparent_layers;
            Hit h;
            if (primary && !bounce && !transparent_layers) {
                const RasterInput hit=primary[pixel];
                h={hit.depth,hit.u,hit.v,hit.triangle};
                if (hit.triangle==-2) {
                    h=trace(origin,d,c.near_clip,c.far_clip,nodes,tris,textures);
                } else if (hit.triangle>=0) {
                    const Triangle &candidate=tris[hit.triangle];
                    if (candidate.alpha_cutoff>0) {
                        const float w=1-hit.u-hit.v;
                        const float u=w*candidate.uv[0]+hit.u*candidate.uv[2]+hit.v*candidate.uv[4];
                        const float v=w*candidate.uv[1]+hit.u*candidate.uv[3]+hit.v*candidate.uv[5];
                        if (surface_opacity(candidate,textures,u,v)<candidate.alpha_cutoff)
                            h=trace(origin,d,c.near_clip,c.far_clip,nodes,tris,textures);
                    }
                }
            } else {
                h=trace(origin,d,bounce?1.e-4f:c.near_clip,bounce?1.e30f:c.far_clip,nodes,tris,textures);
            }
            if (h.triangle<0) {
                // The primary backplate is independent of the authored dome irradiance.
                Vec background=environment_radiance(c,lights,nlights,environments,d,bounce==0);
                color=add(color,multiply(throughput,background));
                if(record_primary) {
                    for(int i=3;i<8;++i) out[i]=0;
                    instances[pixel]=0;
                }
                break;
            }
            const Triangle &tri=tris[h.triangle];
            Vec position=add(origin,mul(d,h.t));
            Vec normal=unit(cross(sub(tri.b,tri.a),sub(tri.c,tri.a)));
            if (dot(normal,d)>0) normal=mul(normal,-1);
            if(record_primary) {
                out[3]=h.t*c.meters;
                out[4]=h.t*sqrtf(dot(d,d))*c.meters;
                out[5]=normal.x;out[6]=normal.y;out[7]=normal.z;
                instances[pixel]=tri.instance;
            }
            const Vec weights={1-h.u-h.v,h.u,h.v};
            Vec smooth=add(mul(tri.normal_a,weights.x),add(mul(tri.normal_b,weights.y),mul(tri.normal_c,weights.z)));
            if(dot(smooth,smooth)>1.e-16f) {
                smooth=unit(smooth);
                if(dot(smooth,normal)<0) smooth=mul(smooth,-1);
                normal=smooth;
            }
            const float u=weights.x*tri.uv[0]+weights.y*tri.uv[2]+weights.z*tri.uv[4];
            const float v=weights.x*tri.uv[1]+weights.y*tri.uv[3]+weights.z*tri.uv[5];
            if(tri.transmission>0 && next_random(sequence)>surface_opacity(tri,textures,u,v)) {
                if(++transparent_layers>64) break;
                origin=add(position,mul(unit(d),1.e-4f));
                --bounce;
                continue;
            }
            normal=mapped_normal(tri,textures,u,v,normal);
            if(dot(normal,d)>0) normal=mul(normal,-1);
            Vec base=add(mul(tri.color_a,weights.x),add(mul(tri.color_b,weights.y),mul(tri.color_c,weights.z)));
            float metallic=dot(weights,tri.metallic), roughness=dot(weights,tri.roughness);
            if(tri.maps[0][0]>=0 || tri.maps[1][0]>=0) {
                if(tri.maps[0][0]>=0) base=multiply(base,sample_map(textures,tri.maps[0],u,v,true));
                if(tri.maps[1][0]>=0) {Vec orm=sample_map(textures,tri.maps[1],u,v,false); metallic*=orm.z;roughness*=orm.y;}
            }
            Vec emission=tri.emission;
            if(tri.maps[3][0]>=0) emission=multiply(emission,sample_map(textures,tri.maps[3],u,v,false));
            color=add(color,mul(multiply(throughput,emission),.31830988618f));
            const Vec view=unit(mul(d,-1.f));
            Vec incoming={0,0,0};
            if(!bounces) incoming=hybrid_environment(c,lights,nlights,environments,base,metallic,roughness,tri.specular,normal,view,position,nodes,tris,textures,opaque_shadows);
            for (int j=0;j<nlights;++j) {
                const Light &lamp=lights[j];
                if(lamp.kind==3.f) continue;
                const bool distant=lamp.kind==1.f;
                const int light_samples=!bounces ? hybrid_light_samples(lamp) : 1;
                for (int light_sample=0;light_sample<light_samples;++light_sample) {
                    Vec direction;
                    float distance;
                    if(!bounces) direction=hybrid_light_direction(lamp,position,light_sample,distance,light_samples);
                    else {
                        Vec emitter=lamp.position;
                        if(lamp.kind==2.f) emitter=add(emitter,add(mul(lamp.edge_u,next_random(sequence)-.5f),
                            mul(lamp.edge_v,next_random(sequence)-.5f)));
                        const Vec toward=distant ? emitter : sub(emitter,position);
                        distance=sqrtf(fmaxf(dot(toward,toward),1.e-8f));
                        direction=mul(toward,1.f/distance);
                        if(distant && lamp.angle>0) direction=hemisphere(direction,
                            1-next_random(sequence)*(1-cosf(lamp.angle)),6.28318530718f*next_random(sequence));
                    }
                    const float dist2=distance*distance;
                    float cosine=fmaxf(dot(normal,direction),0.f);
                    const float end=distant ? 1.e30f : distance-1.e-4f;
                    if(lamp.kind==2.f) {
                        // USD rectangles emit along local -Z; area is folded into radiance on the host.
                        cosine*=fmaxf(dot(unit(cross(lamp.edge_u,lamp.edge_v)),direction),0.f);
                    }
                    float visibility=1.f;
                    if (cosine>0 && lamp.casts_shadow>0) {
                        if (shadow)
                            visibility=hybrid_shadow(x,y,size,j,light_sample,primary,tris,shadow,tri,h.t);
                        if(!shadow || visibility<0)
                            visibility=shadow_transmission(add(position,mul(normal,1.e-4f)),direction,end,
                                nodes,tris,textures,opaque_shadows);
                    }
                    if (cosine>0 && visibility>0) {
                        const Vec brdf=direct_brdf(base,metallic,roughness,tri.specular,normal,view,direction);
                        incoming=add(incoming,mul(multiply(brdf,lamp.radiance),
                            cosine*visibility/(light_samples*(distant ? 1.f : dist2))));
                    }
                }
            }
            color=add(color,multiply(throughput,incoming));
            if(bounce==bounces) break;
            Vec weight;
            if(!sample_surface(base,metallic,roughness,tri.specular,normal,view,sequence,d,weight)) break;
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
    if (sample_end==spp) rgb=mul(rgb,1.f/spp);
    out[0]=rgb.x; out[1]=rgb.y; out[2]=rgb.z;
}
void link_subtrees(Node *nodes,int index,int next) {
    Node &node=nodes[index];
    const int right=node.next;
    node.next=next;
    if (!node.count) {
        link_subtrees(nodes,node.first,right);
        link_subtrees(nodes,right,next);
    }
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

extern "C" int tianshu_hybrid_shadow_samples() {
    return shadow_sample_count;
}

extern "C" int tianshu_hybrid_environment_samples() {
    return 32;
}

extern "C" void tianshu_set_render_progress(RenderProgress progress) {
    render_progress = progress;
}

extern "C" void tianshu_set_tile_checkpoint(TileCheckpoint checkpoint) {
    tile_checkpoint = checkpoint;
}

extern "C" void tianshu_set_render_start_pixel(int first_pixel) {
    render_start_pixel = first_pixel;
}

struct DeviceScene {
    explicit DeviceScene(int ordinal): gpu(ordinal) {}
    const int gpu;
    Buffer triangles, tree, lamps, textures, environments, primary;
    int faces=0, projection_groups=1;
    size_t primary_capacity=0;
    bool opaque_shadows=true;
};

#define CHECK(call) do { cudaError_t e=(call); if(e!=cudaSuccess) return cudaGetErrorString(e); } while(0)
static const char *upload_scene(DeviceScene &scene,const uchar4 *maps,int npixels,
        const float4 *envmaps,int nenvpixels,const Triangle *tris,int ntris,
        const Node *nodes,int nnodes,const Light *lights,int nlights) {
    if(npixels) { CHECK(scene.textures.allocate(sizeof(uchar4)*size_t(npixels),maps)); }
    if(nenvpixels) { CHECK(scene.environments.allocate(sizeof(float4)*size_t(nenvpixels),envmaps)); }
    CHECK(scene.triangles.allocate(sizeof(Triangle)*size_t(ntris),tris));
    scene.faces=ntris;
    scene.projection_groups=nnodes>=63 ? (nnodes+1)/64 : 1;
    std::unique_ptr<Node[]> linked_nodes(new (std::nothrow) Node[nnodes]);
    if (!linked_nodes) return "Could not allocate COREX traversal nodes";
    for (int index=0; index<nnodes; ++index) linked_nodes[index]=nodes[index];
    link_subtrees(linked_nodes.get(),0,-1);
    CHECK(scene.tree.allocate(sizeof(Node)*size_t(nnodes),linked_nodes.get()));
    for (int index=0; index<ntris; ++index) {
        if (tris[index].transmission>0) {
            scene.opaque_shadows=false;
            break;
        }
    }
    if(nlights) { CHECK(scene.lamps.allocate(sizeof(Light)*size_t(nlights),lights)); }
    return nullptr;
}

extern "C" const char *tianshu_prepare_raster_kernels(int gpu,int native_visibility,int sparse_shadows) {
    CHECK(cudaSetDevice(gpu));
    cudaFuncAttributes attributes{};
    // CoreX resolves device functions on their first launch using its command queue.
    // Load the code before any scene kernels enter the queue.
    if (native_visibility) {
        CHECK(cudaFuncGetAttributes(&attributes,project_visible_groups));
        CHECK(cudaFuncGetAttributes(&attributes,raster_large_triangles));
        CHECK(cudaFuncGetAttributes(&attributes,write_raster_fragments));
    }
    if (sparse_shadows) {
        CHECK(cudaFuncGetAttributes(&attributes,sample_hybrid_shadows));
    }
    CHECK(cudaFuncGetAttributes(&attributes,render));
    return nullptr;
}

extern "C" const char *tianshu_prepare_render_scene(int gpu,const uchar4 *maps,int npixels,
        const float4 *envmaps,int nenvpixels,const Triangle *tris,int ntris,
        const Node *nodes,int nnodes,const Light *lights,int nlights,DeviceScene **output) {
    *output=nullptr;
    CHECK(cudaSetDevice(gpu));
    std::unique_ptr<DeviceScene> scene(new (std::nothrow) DeviceScene(gpu));
    if (!scene) return "Could not allocate COREX scene handle";
    if (const char *error=upload_scene(*scene,maps,npixels,envmaps,nenvpixels,tris,ntris,nodes,nnodes,lights,nlights))
        return error;
    *output=scene.release();
    return nullptr;
}

extern "C" void tianshu_release_render_scene(DeviceScene *scene) {
    if (scene) {
        cudaSetDevice(scene->gpu);
        delete scene;
    }
}

static const char *render_frame(int gpu,const Camera *c,int size,int spp,int bounces,unsigned seed,
        const uchar4 *maps,int npixels,const float4 *envmaps,int nenvpixels,const Triangle *tris,int ntris,const Node *nodes,int nnodes,const Light *lights,int nlights,
        float *out,int *ids,char *pci,const RasterInput *primary,DeviceScene *prepared=nullptr,bool sparse_shadows=false) {
    Buffer image,labels,shadow;
    DeviceScene temporary(gpu);
    size_t n=size_t(size)*size;
    if (render_start_pixel<0 || size_t(render_start_pixel)>n ||
        (size_t(render_start_pixel)!=n && render_start_pixel%render_tile_pixels))
        return "Invalid COREX restart pixel";
    CHECK(cudaSetDevice(gpu));
    CHECK(cudaDeviceGetPCIBusId(pci,32,gpu));
    if (size_t(render_start_pixel)==n) return nullptr;
    if (!prepared) {
        if (const char *error=upload_scene(temporary,maps,npixels,envmaps,nenvpixels,tris,ntris,nodes,nnodes,lights,nlights))
            return error;
        prepared=&temporary;
    }
    if (prepared->gpu!=gpu) return "COREX scene was prepared on another GPU";
    CHECK(image.allocate(n*8*sizeof(float)));
    CHECK(labels.allocate(n*sizeof(int)));
    if (sparse_shadows && primary && nlights) {
        const int width=(size+shadow_stride-1)/shadow_stride;
        const int samples=width*width*nlights;
        CHECK(shadow.allocate(size_t(samples)*shadow_sample_count*sizeof(float)));
        sample_hybrid_shadows<<<(samples+127)/128,128>>>(*c,size,primary,
            static_cast<const Node *>(prepared->tree.ptr),static_cast<const Triangle *>(prepared->triangles.ptr),
            static_cast<const Light *>(prepared->lamps.ptr),nlights,
            static_cast<const uchar4 *>(prepared->textures.ptr),prepared->opaque_shadows,
            static_cast<float *>(shadow.ptr));
        CHECK(cudaGetLastError());
    }
    // A full production frame takes billions of paths. Finish bounded launches so
    // the device can service other contexts between tiles on non-preemptive hardware.
    constexpr int maxSamples = 8;
    for (int firstPixel=render_start_pixel; firstPixel<int(n); firstPixel+=render_tile_pixels) {
        const int remainingPixels=int(n)-firstPixel;
        const int pixelCount=remainingPixels<render_tile_pixels ? remainingPixels : render_tile_pixels;
        for (int firstSample=0; firstSample<spp; firstSample+=maxSamples) {
            const int sampleEnd=firstSample+maxSamples<spp ? firstSample+maxSamples : spp;
            render<<<(pixelCount+127)/128,128>>>(*c,size,spp,bounces,seed,
                firstPixel,pixelCount,firstSample,sampleEnd,(const Node *)prepared->tree.ptr,(const Triangle *)prepared->triangles.ptr,
                (const Light *)prepared->lamps.ptr,nlights,(const uchar4 *)prepared->textures.ptr,(const float4 *)prepared->environments.ptr,
                prepared->opaque_shadows,(float *)image.ptr,(int *)labels.ptr,primary,static_cast<const float *>(shadow.ptr));
            CHECK(cudaGetLastError());
            CHECK(cudaDeviceSynchronize());
        }
        // Read back each completed tile. A 2048-square frame otherwise issues a
        // single 128 MiB synchronous copy for the color and geometry channels.
        const size_t channelOffset=size_t(firstPixel)*8;
        CHECK(cudaMemcpy(out+channelOffset,static_cast<float *>(image.ptr)+channelOffset,
                         size_t(pixelCount)*8*sizeof(float),cudaMemcpyDeviceToHost));
        CHECK(cudaMemcpy(ids+firstPixel,static_cast<int *>(labels.ptr)+firstPixel,
                         size_t(pixelCount)*sizeof(int),cudaMemcpyDeviceToHost));
        if (tile_checkpoint && !tile_checkpoint(firstPixel+pixelCount))
            return "Could not publish the COREX tile checkpoint";
        if (render_progress) render_progress(firstPixel+pixelCount, int(n));
    }
    return nullptr;
}

extern "C" const char *tianshu_render_v7(int gpu,const Camera *c,int size,int spp,int bounces,unsigned seed,
        const uchar4 *maps,int npixels,const float4 *envmaps,int nenvpixels,const Triangle *tris,int ntris,
        const Node *nodes,int nnodes,const Light *lights,int nlights,float *out,int *ids,char *pci) {
    return render_frame(gpu,c,size,spp,bounces,seed,maps,npixels,envmaps,nenvpixels,tris,ntris,
        nodes,nnodes,lights,nlights,out,ids,pci,nullptr);
}

extern "C" const char *tianshu_raster_resident(DeviceScene *scene,const Camera *camera,int size,RasterInput **output) {
    CHECK(cudaSetDevice(scene->gpu));
    const int faces=scene->faces;
    const auto *triangles=static_cast<const Triangle *>(scene->triangles.ptr);
    Buffer depth, large, large_count;
    const size_t pixels=size_t(size)*size;
    if (scene->primary_capacity<pixels) {
        if (scene->primary.ptr) {
            CHECK(cudaFree(scene->primary.ptr));
            scene->primary.ptr=nullptr;
            scene->primary_capacity=0;
        }
        CHECK(scene->primary.allocate(pixels*sizeof(RasterInput)));
        scene->primary_capacity=pixels;
    }
    CHECK(depth.allocate(pixels*sizeof(unsigned long long)));
    CHECK(cudaMemset(depth.ptr,0xff,pixels*sizeof(unsigned long long)));
    const int groups=scene->projection_groups;
    const int max_group_faces=(faces+groups-1)/groups;
    const int group_batch=std::max(1,(1<<21)/max_group_faces);
    const int queue_capacity=std::min(faces,group_batch*max_group_faces);
    CHECK(large.allocate(sizeof(ScreenTriangle)*size_t(queue_capacity)));
    CHECK(large_count.allocate(sizeof(int)));
    auto *winner=static_cast<unsigned long long *>(depth.ptr);
    auto *queue=static_cast<ScreenTriangle *>(large.ptr);
    auto *count=static_cast<int *>(large_count.ptr);
    const auto *tree=static_cast<const Node *>(scene->tree.ptr);
    for (int offset=0;offset<groups;offset+=group_batch) {
        const int length=std::min(groups-offset,group_batch);
        CHECK(cudaMemset(count,0,sizeof(int)));
        project_visible_groups<<<length,256>>>(*camera,size,triangles,tree,faces,groups,offset,winner,queue,count);
        CHECK(cudaGetLastError());
        raster_large_triangles<<<256,128>>>(*camera,size,triangles,queue,count,winner);
        CHECK(cudaGetLastError());
    }
    write_raster_fragments<<<(pixels+255)/256,256>>>(*camera,size,triangles,winner,static_cast<RasterInput *>(scene->primary.ptr));
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
    *output=static_cast<RasterInput *>(scene->primary.ptr);
    return nullptr;
}

extern "C" const char *tianshu_shade_raster(int gpu,const Camera *c,int size,unsigned seed,
        const uchar4 *maps,int npixels,const float4 *envmaps,int nenvpixels,const Triangle *tris,int ntris,
        const Node *nodes,int nnodes,const Light *lights,int nlights,float *out,int *ids,char *pci,
        const RasterInput *primary) {
    return render_frame(gpu,c,size,1,0,seed,maps,npixels,envmaps,nenvpixels,tris,ntris,
        nodes,nnodes,lights,nlights,out,ids,pci,primary);
}

extern "C" const char *tianshu_shade_resident(DeviceScene *scene,const Camera *camera,int size,
        unsigned seed,int nlights,float *out,int *ids,char *pci,const RasterInput *primary,int sparse_shadows) {
    if (!scene) return "Missing COREX scene handle";
    return render_frame(scene->gpu,camera,size,1,0,seed,nullptr,0,nullptr,0,nullptr,0,nullptr,0,
        nullptr,nlights,out,ids,pci,primary,scene,sparse_shadows!=0);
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

"""Shared bitmap composition for polygon, rounded and pivot transitions."""


def frame(before, after, effect, progress):
    import numpy as np
    from PIL import Image
    from .slideshow_rules import EFFECTS, RULES
    if RULES[EFFECTS.index(effect)][2] == "pivot":
        from .slideshow_pivot import frame as pivot_frame
        return pivot_frame(before, after, effect, progress)
    if RULES[EFFECTS.index(effect)][2] == "rounded":
        from .slideshow_rounded import mask
    else:
        from .slideshow_polygon import mask
    params = RULES[EFFECTS.index(effect)][3]
    if params.get("rotation") and params["original"] in (150, 151, 152):
        from .slideshow_random import bitmap_seed
        visible = mask(effect, *before.size, progress, bitmap_seed(after)&1)
    else:
        visible = mask(effect, *before.size, progress)
    return Image.fromarray(np.where(visible[:, :, None], np.asarray(after), np.asarray(before)))


def player(language):
    if language == "cpp":
        return r"""
inline bool transitionHasRegion(int id){return transitionHasPolygon(id)||transitionHasRounded(id)||transitionPivotNumber(id);}
inline void transitionRegionPaint(int id,int w,int h,double p,unsigned char* output,int outputStride,
const unsigned char* incoming,int incomingStride,int pixelStep=4,int channels=3,int red=0){
if(transitionPivotNumber(id)){
transitionPivotPaint(id,w,h,p,output,outputStride,incoming,incomingStride,pixelStep,channels);return;}
int parity=transitionUsesHandleDirection(id)?transitionRandomSeed(incoming,w,h,incomingStride,red,pixelStep)&1:0;
auto mask=transitionHasRounded(id)?transitionRoundedMask(id,w,h,p):transitionPolygonMask(id,w,h,p,parity);
for(int y=0;y<h;++y)for(int x=0;x<w;++x)if(mask[size_t(y)*w+x]){
auto* dst=output+std::ptrdiff_t(y)*outputStride+x*pixelStep;
const auto* src=incoming+std::ptrdiff_t(y)*incomingStride+x*pixelStep;
for(int c=0;c<channels;++c)dst[c]=src[c];}}
"""
    return r"""
function transitionHasRegion(id){return transitionHasPolygon(id)||transitionHasRounded(id)||!!transitionPivotNumber(id);}
function transitionRegionPaint(id,w,h,p,output,incoming,pixelStep=4,channels=4){
if(transitionPivotNumber(id)){transitionPivotPaint(id,w,h,p,output,incoming,pixelStep,channels);return;}
const parity=transitionUsesHandleDirection(id)?transitionRandomSeed(incoming,w,h,w*pixelStep,0,pixelStep)&1:0;
const mask=transitionHasRounded(id)?transitionRoundedMask(id,w,h,p):transitionPolygonMask(id,w,h,p,parity);
for(let i=0;i<mask.length;++i)if(mask[i])
for(let c=0;c<channels;++c)output[i*pixelStep+c]=incoming[i*pixelStep+c];}
"""

#define PI 3.14159265359

uniform float     factor = 0.5;    // 0…1 → 2…20 wedges
uniform float     rotate = 0;    // 0…1 → 0…2π

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    // 1) normalize and center
    vec2 uv  = fragCoord.xy / iResolution.xy;
    vec2 pos = uv - 0.5;
    pos.x   *= iResolution.x / iResolution.y;

    // 2) polar coords
    float r    = length(pos);
    float ang0 = atan(pos.y, pos.x);

    // 3) apply and wrap rotation into [0…2π)
    float rot   = rotate * 2.0 * PI;
    float full  = 2.0 * PI;
    float ang   = mod(ang0 + rot + full, full);

    // 4) integer slice count 2…20
    int slices = int(floor(mix(1.0, 20.0, clamp(factor,0.0,1.0)) + 0.5));
    float sliceAngle = full / float(slices);

    // 5) fold into first wedge
    float m = mod(ang, sliceAngle);
    ang = abs(m - sliceAngle * 0.5);

    // 6) back to cartesian, undo aspect, recenter
    vec2 p = vec2(cos(ang), sin(ang)) * r;
    p.x   /= (iResolution.x / iResolution.y);
    vec2 sampleUv = p + 0.5;

    // 7) sample (optional: clamp sampleUv to [0,1] if you see tiny edge artifacts)
    fragColor = texture(iChannel0, clamp(sampleUv, 0.0, 1.0));
}

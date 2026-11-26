// kaleido — the fold as one fragment shader.
//
// A transliteration of kaleido/noise.py, kaleido/mapping.py (build_maps) and the per-pixel parts of
// kaleido/render_cpu.py and kaleido/grade.py. The CPU code is the reference; tests/test_gpu_*.py
// measure this file against it. Do not "improve" the maths here without changing it there too.
//
// This file has no declarations of its own: gpu/gen_shader.py prepends a generated block that
// declares every parameter either as a `uniform float` (performance controls, addressable over OSC
// in Vimix as /vimix/<clone>/uniform sf <name> <value>) or as a `const` (setup values baked in).
// The same text runs in Vimix (Clone -> Custom shader) and in the headless/live Python hosts, which
// prepend Vimix's own preamble (gpu/vimix_preamble.glsl).
//
// Conventions are Vimix's (measured: an output capture against the headless host): its frame
// buffers are drawn with a flipped projection, so fragCoord runs y-down from the top-left and
// textures are stored top-down. That is the CPU's convention too, so no flips are needed anywhere
// in the shader. The Python hosts follow suit: the harness uploads and reads back top-down, and
// the live window flips once through iTransform (which Vimix's own footer applies).

#define PI  3.14159265358979
#define TAU 6.28318530717959
#define DEG (PI / 180.0)

// ------------------------------------------------------------------ noise (kaleido/noise.py)

const vec3 KG[12] = vec3[12](
    vec3( 1, 1, 0), vec3(-1, 1, 0), vec3( 1,-1, 0), vec3(-1,-1, 0),
    vec3( 1, 0, 1), vec3(-1, 0, 1), vec3( 1, 0,-1), vec3(-1, 0,-1),
    vec3( 0, 1, 1), vec3( 0,-1, 1), vec3( 0, 1,-1), vec3( 0,-1,-1));

int k_hash(ivec3 c, int seed) {
    // uint arithmetic wraps mod 2^32 by definition: that is the `& 0xFFFFFFFF` in the Python.
    uint h = uint(c.x) * 374761393u + uint(c.y) * 668265263u + uint(c.z) * 1274126177u
           + uint(seed) * 2147483647u;
    h = (h ^ (h >> 13u)) * 1274126177u;
    h = h ^ (h >> 16u);
    return int(h % 12u);
}

float k_corner(vec3 d, ivec3 c, int seed) {
    float t = 0.6 - dot(d, d);
    if (t <= 0.0) return 0.0;
    t *= t;
    return t * t * dot(KG[k_hash(c, seed)], d);
}

float simplex3(vec3 p, int seed) {
    float s = (p.x + p.y + p.z) * (1.0 / 3.0);
    ivec3 i = ivec3(floor(p + s));
    float t = float(i.x + i.y + i.z) * (1.0 / 6.0);
    vec3 x0 = p - (vec3(i) - t);
    ivec3 i1, i2;
    if (x0.x >= x0.y) {
        if (x0.y >= x0.z)      { i1 = ivec3(1, 0, 0); i2 = ivec3(1, 1, 0); }
        else if (x0.x >= x0.z) { i1 = ivec3(1, 0, 0); i2 = ivec3(1, 0, 1); }
        else                   { i1 = ivec3(0, 0, 1); i2 = ivec3(1, 0, 1); }
    } else {
        if (x0.y < x0.z)       { i1 = ivec3(0, 0, 1); i2 = ivec3(0, 1, 1); }
        else if (x0.x < x0.z)  { i1 = ivec3(0, 1, 0); i2 = ivec3(0, 1, 1); }
        else                   { i1 = ivec3(0, 1, 0); i2 = ivec3(1, 1, 0); }
    }
    const float g3 = 1.0 / 6.0;
    float n = k_corner(x0, i, seed);
    n += k_corner(x0 - vec3(i1) + g3, i + i1, seed);
    n += k_corner(x0 - vec3(i2) + 2.0 * g3, i + i2, seed);
    n += k_corner(x0 - 1.0 + 3.0 * g3, i + 1, seed);
    return 32.0 * n;
}

// Fractional octaves fade the last one in, which is what makes warp_oct continuous.
float fbm3(vec3 p, float octaves, int seed) {
    float total = 0.0, norm = 0.0, amp = 1.0, f = 1.0;
    int n = int(ceil(octaves));
    for (int o = 0; o < 8; ++o) {
        if (o >= n) break;
        float w = min(1.0, octaves - float(o));
        total += w * amp * simplex3(p * f, seed + o);
        norm += w * amp;
        amp *= 0.5;
        f *= 2.0;
    }
    return total / max(norm, 1e-9);
}

// ------------------------------------------------------------------ map helpers (kaleido/mapping.py)

float k_smoothstep(float a, float b, float x) {   // GLSL's smoothstep is undefined for a >= b
    float t = clamp((x - a) / (b - a), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

float wedge_x(float theta, float seam, float n) {
    float k = floor(n);
    float f = n - k;
    float w = TAU / n;
    float wn = max(f * w, 1e-6);
    float t = mod(theta - seam, TAU);
    float psi = t / w;
    if (t < wn) psi += (1.0 - f) * k_smoothstep(0.0, 1.0, t / wn);
    else        psi += 1.0 - f;
    return 2.0 * psi;
}

float fold_angle(float x, float n, float soft) {
    float alpha = PI / n;
    float c = 1.0 - soft * soft;
    // asin(c*sin(u)) / asin(c), written through atan: identical in exact arithmetic, but this GPU's
    // asin is its least accurate transcendental (3.9e-4 vs atan's 2.9e-6, docs/live E A4-A5).
    float sa = clamp(c * sin(0.5 * PI * x), -1.0, 1.0);
    float s = atan(sa, sqrt(max(1.0 - sa * sa, 0.0))) / atan(c, sqrt(max(1.0 - c * c, 0.0)));
    float k = soft / 3.0;
    float a = (sqrt(s * s + k * k) - k) / (sqrt(1.0 + k * k) - k);
    return alpha * a;
}

vec2 curl_fbm(vec3 p, float octaves, int seed) {
    const float e = 0.02;
    float dy = fbm3(p + vec3(0, e, 0), octaves, seed) - fbm3(p - vec3(0, e, 0), octaves, seed);
    float dx = fbm3(p + vec3(e, 0, 0), octaves, seed) - fbm3(p - vec3(e, 0, 0), octaves, seed);
    return vec2(dy, -dx) / (2.0 * e);
}

// Zone boxes are stored as frame fractions (x, y, w, h) and resolved against the live aspect here,
// exactly as params.resolve() does, so one shader text works at any output size.
vec4 k_box(vec4 b, float aspect) {   // -> cx, cy, hw, hh in frame heights
    return vec4((b.x + b.z * 0.5 - 0.5) * aspect, b.y + b.w * 0.5 - 0.5, b.z * 0.5 * aspect, b.w * 0.5);
}

float box_d(vec2 p, vec4 box, float time) {
    vec2 q = abs((p - box.xy) / box.zw);
    float n = safe_power;
    float d = pow(pow(q.x, n) + pow(q.y, n), 1.0 / n);
    float f = safe_wobfreq;
    return d + safe_wobble * fbm3(vec3(p * f, 11.3 + 0.2 * time), 2.0, K_SEED + 101);
}

vec2 to_source(vec2 q, vec2 src) {
    vec2 s = q * src_scale;
    float r = src_rot * DEG;
    float cr = cos(r), sr = sin(r);
    vec2 u = vec2(cr * s.x - sr * s.y + src_ox + src_cx, sr * s.x + cr * s.y + src_oy + src_cy);
    return vec2(u.x * src.y + 0.5 * src.x, u.y * src.y + 0.5 * src.y);
}

// ------------------------------------------------------------------ the map (mapping.py:build_maps)

struct KMap {
    vec2 uv;      // source pixel coordinate, CPU convention (x right, y down, texel centres at integers)
    float m;      // pattern calm mask
    float hue;    // per-wedge hue shift, radians
    float m_tone; // tone-zone mask
    float r_norm; // distance from the hub, frame heights (for mix_shape 2)
    float dbox;   // zone distance (for mix_shape 3)
};

KMap kaleido_map(vec2 fragCoord, vec2 R, vec2 src, float time) {
    KMap o;
    float aspect = R.x / R.y;
    // screen coordinates in frame heights, y down (the CPU's px, py)
    vec2 p = (fragCoord - 0.5 * R) / R.y;

    vec4 sb = k_box(K_SAFE_BOX, aspect);
    bool on = K_SAFE_ON > 0.5;
    float dbox = on ? box_d(p, sb, time) : 2.0;
    float m = on ? 1.0 - k_smoothstep(1.0 - safe_feather, 1.0 + safe_feather, dbox) : 0.0;
    float m_tone = 0.0;
    if (K_TONE_ON > 0.5) {
        float dt = box_d(p, k_box(K_TONE_BOX, aspect), time);
        m_tone = 1.0 - k_smoothstep(1.0 - safe_feather, 1.0 + safe_feather, dt);
    }
    bool frame = K_FOLD_MODE > 0.5;
    float zk = K_CALM_ZOOM * m;

    float n = fold_n;
    float phi = fold_rot * DEG;
    float soft = clamp(fold_soft, 0.0, 0.9);
    float z = time * warp_speed + warp_phase + 3.7;
    float wf = warp_freq;
    float wamp = warp_amp * 0.01 / max(warp_freq, 1e-3) * (1.0 - calm_warp * m);

    float theta, r, core_r, r_edge = 0.0, perim = 0.0;
    vec2 pl;
    if (frame) {
        vec2 w = curl_fbm(vec3(p * wf + vec2(7.1, 2.9), z), warp_oct, K_SEED);
        vec2 b = (p + wamp * w - sb.xy) / sb.zw;
        theta = atan(b.y, b.x);
        r_edge = sqrt(pow(sb.z * cos(theta), 2.0) + pow(sb.w * sin(theta), 2.0));
        perim = 4.0 * (sb.z + sb.w);
        core_r = dbox;
        r = length(b);
        pl = (p - sb.xy) * (1.0 - zk);
    } else {
        float zoom = exp(-view_logzoom);
        vec2 d = (p - vec2(fold_cx, fold_cy)) * zoom;
        vec2 w = curl_fbm(vec3(d * wf + vec2(7.1, 2.9), z), warp_oct, K_SEED);
        d += wamp * w;
        r = length(d);
        theta = atan(d.y, d.x);
        core_r = r;
        pl = d;
    }

    // per-wedge drift: noise on a circle in theta, periodic with no seam
    float rho = max(n / TAU * wedge_freq, 1e-3);
    vec2 g = vec2(cos(theta), sin(theta)) * rho;
    float gz = (time * warp_speed + warp_phase) * 0.5;
    float g1 = fbm3(vec3(g, gz + 0.0),  2.0, K_SEED + 211);
    float g2 = fbm3(vec3(g, gz + 17.1), 2.0, K_SEED + 223);
    float g3 = fbm3(vec3(g, gz + 31.7), 2.0, K_SEED + 227);
    float g4 = fbm3(vec3(g, gz + 43.3), 2.0, K_SEED + 229);
    float g5 = fbm3(vec3(g, gz + 57.9), 2.0, K_SEED + 233);
    float wk = 1.0 - calm_wedge * m;
    float rot_d = wedge_rot * DEG * g1 * wk;
    float scl_d = exp(wedge_scale * g2 * wk);
    float hue = wedge_hue * DEG * g3 * wk;
    vec2 sh = wedge_shift * vec2(g4, g5) * wk;

    // core disc
    float rc = core_radius * (1.0 + core_wobble * fbm3(vec3(cos(theta) * 1.3, sin(theta) * 1.3, 5.5), 2.0, K_SEED + 307));
    float cm = 0.0;
    if (rc > 1e-6) cm = 1.0 - k_smoothstep(rc * (1.0 - core_feather), rc * (1.0 + core_feather), core_r);

    // fold.seam = None: the squeezed wedge faces away from the calm zone (params.resolve)
    float seam = K_FOLD_SEAM;
    if (K_SEAM_AUTO > 0.5) {
        if (frame)   seam = sb.x <= 0.0 ? 0.0 : 180.0;
        else if (on) seam = atan(fold_cy - sb.y, fold_cx - sb.x) / DEG;
        else         seam = 0.0;
    }
    float x = wedge_x(theta, seam * DEG, n) + phi * n / PI;
    float a_f = fold_angle(x, n, soft);

    vec2 uv;
    if (frame) {
        float s_out = (dbox - 1.0) * r_edge * scl_d * (1.0 - zk);
        float qx = (a_f + rot_d) / (PI / n) * (perim / (2.0 * n)) * (1.0 - zk) + sh.x;
        uv = to_source(vec2(qx, s_out + sh.y), src);
    } else {
        float rr = r * scl_d * (1.0 - zk);
        uv = to_source(rr * vec2(cos(a_f + rot_d), sin(a_f + rot_d)) + sh, src);
    }
    if (cm > 0.0) uv = mix(uv, to_source(pl * core_scale, src), cm);

    o.uv = uv; o.m = m; o.hue = hue; o.m_tone = m_tone; o.r_norm = r; o.dbox = dbox;
    return o;
}

// ------------------------------------------------------------------ sampling (render_cpu.py)

vec3 srgb_to_linear(vec3 c) {
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}
vec3 linear_to_srgb(vec3 c) {
    c = clamp(c, 0.0, 1.0);
    return mix(12.92 * c, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c));
}

// Mirror addressing like render_cpu._wrap: every coordinate is valid and no source edge shows.
// Texel j is centred at x = j in the CPU convention and at (j + 0.5)/W in GL, hence the +0.5.
vec2 k_tc(vec2 uv, vec2 src) {
    vec2 t = mod((uv + 0.5) / src, 2.0);
    return mix(t, 2.0 - t, step(1.0, t));
}

vec3 k_fetch(vec2 uv, vec2 src, float lod) {
    vec3 c = textureLod(iChannel0, k_tc(uv, src), lod).rgb;
    return K_SRGB_TEXTURE ? c : srgb_to_linear(c);
}

// Pixel footprint from the map's screen-space derivatives (render_cpu._footprint_lod).
// K_AA: 0 = one sample; 1 = LOD from the footprint (needs a mipmapped input); 2 = supersample the
// footprint with up to 4x4 taps at level 0 (works on any input, e.g. an unpatched Vimix clone);
// 3 = the same taps, each from the mip level matching its share of the footprint. Without mips
// (GL_LINEAR min filter) the LOD is ignored and 3 behaves exactly like 2, so it is always safe.
vec3 k_sample(vec2 uv, vec2 src, float bias) {
    vec2 ddx = dFdx(uv), ddy = dFdy(uv);
    if (K_AA == 0) return k_fetch(uv, src, 0.0);
    float f = dot(ddx, ddx) + dot(ddy, ddy);
    float det = abs(ddx.x * ddy.y - ddy.x * ddx.y);
    float s1 = sqrt(f + 2.0 * det), s2 = sqrt(max(f - 2.0 * det, 0.0));
    float major = 0.5 * (s1 + s2), minor = 0.5 * abs(s1 - s2);
    if (K_AA == 1) {
        float lod = (1.0 - render_sharp) * log2(max(major, 1.0)) + render_sharp * log2(max(minor, 1.0));
        return k_fetch(uv, src, lod + bias);
    }
    // K_AA == 2, 3: n x n taps spread over the footprint parallelogram, n from its size (and sharp)
    float size = mix(major, minor, render_sharp) * exp2(bias);
    int nt = int(clamp(ceil(size), 1.0, 4.0));
    float tap_lod = K_AA == 3 ? max(log2(size / float(nt)), 0.0) : 0.0;
    vec3 acc = vec3(0.0);
    for (int j = 0; j < 4; ++j) {
        if (j >= nt) break;
        for (int i = 0; i < 4; ++i) {
            if (i >= nt) break;
            vec2 o = (vec2(i, j) + 0.5) / float(nt) - 0.5;
            acc += k_fetch(uv + ddx * o.x + ddy * o.y, src, tap_lod);
        }
    }
    return acc / float(nt * nt);
}

vec3 hue_rotate(vec3 c, float a) {
    float co = cos(a), s = sin(a) * 0.5773502691896258, k = (1.0 - co) / 3.0;
    return max(vec3((co + k) * c.r + (k - s) * c.g + (k + s) * c.b,
                    (k + s) * c.r + (co + k) * c.g + (k - s) * c.b,
                    (k - s) * c.r + (k + s) * c.g + (co + k) * c.b), 0.0);
}

// ------------------------------------------------------------------ grade (grade.py, per-pixel parts)
// Not ported, because they need the whole image: the `flatten` look's median, ambient_tint, and the
// slide look's auto-gain. Exposure, the zone dim, the range shoulder, desat, edge vibrance and the
// vignette are per pixel and are here.

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

vec3 k_grade(vec3 rgb, float m, vec2 fragCoord, vec2 R) {
    float ev = grade_exposure + (K_CALM_MODE != 0 ? K_CALM_DIM * m : 0.0);
    rgb *= exp2(ev);
    if (K_CALM_MODE == 2) {   // range: roll highlights off towards a ceiling, keep colour
        float ceil_ = K_CALM_CEILING, knee = K_CALM_KNEE * ceil_;
        float y = dot(rgb, LUMA);
        float ys = y > knee ? knee + (ceil_ - knee) * (1.0 - exp(-(y - knee) / (ceil_ - knee))) : y;
        rgb *= (y + m * (ys - y)) / max(y, 1e-6);
    }
    float y = dot(rgb, LUMA);
    float desat = K_CALM_MODE != 0 ? mix(grade_desat, K_CALM_DESAT, m) : grade_desat;
    rgb = y + (rgb - y) * (1.0 - desat);
    vec2 xy = fragCoord - 0.5;  // pixel indices, as numpy's mgrid gives them
    float rr = length((xy - 0.5 * R) / (0.5 * R)) / sqrt(2.0);
    if (grade_edge_sat > 0.0) {
        float t = clamp((rr - K_EDGE_START) / (1.0 - K_EDGE_START), 0.0, 1.0);
        float mx = max(rgb.r, max(rgb.g, rgb.b)), mn = min(rgb.r, min(rgb.g, rgb.b));
        float dull = 1.0 - (mx - mn) / max(mx, 1e-6);
        float yy = dot(rgb, LUMA);
        rgb = max(yy + (rgb - yy) * (1.0 + grade_edge_sat * t * t * (3.0 - 2.0 * t) * dull), 0.0);
    }
    if (grade_vignette > 0.0) {
        float t = clamp((rr - 0.35) / 0.65, 0.0, 1.0);
        rgb *= 1.0 - grade_vignette * t * t * (3.0 - 2.0 * t);
    }
    return max(rgb, 0.0);
}

// ------------------------------------------------------------------ the mix (docs/live/live-kaleido.md §6)
// fold_mix: 1 = all fold, 0 = the untouched input. mix_shape (stepped):
//   0 flat crossfade
//   1 screen: the two images add like overlapping projectors, so the input can be brought in under a full
//     fold without either going muddy. fold_mix 1 is the fold alone, 0.5 both at full, 0 the input alone.
//   2 the fold blooms out from the hub, 3 a wobbling wipe from the zone edge
//   4 luma key: the input on top, its dark parts (luma below mix_key) see-through to the fold
//   5 lighten: each colour channel takes the brighter image (Vimix's "Lighten only", GL_MAX), so both
//     keep their detail with nothing half-transparent. fold_mix as in 1: 0.5 is both at full strength.
//   6 the calm zone keeps the input longest (keyboard only; the guide uses it to show the zone)
// 4 uses a crisp key so little ends up half-transparent; fold_mix scales the fold's share.
// fold and orig are display (sRGB) colours.
float k_luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
float k_mix_weight(KMap k, float aspect, vec3 fold, vec3 orig) {  // the fold's weight (not used by 1 and 5)
    int shape = int(round(mix_shape));
    if (shape <= 1) return fold_mix;
    if (shape == 4) {
        float w = min(0.07, mix_key);
        return fold_mix * (1.0 - k_smoothstep(mix_key - w, mix_key + w, k_luma(orig)));
    }
    float f = shape == 6 ? k.m
            : shape == 2 ? clamp(k.r_norm / (0.5 * sqrt(aspect * aspect + 1.0)), 0.0, 1.0)
            : clamp(1.0 - 0.5 * k.dbox, 0.0, 1.0);
    const float s = 0.15;
    return k_smoothstep(f - s, f + s, fold_mix * (1.0 + 2.0 * s) - s);
}

vec3 k_mix(KMap k, float aspect, vec3 fold, vec3 orig) {
    int shape = int(round(mix_shape));
    if (shape == 1 || shape == 5) {  // each side at full strength over the middle of fold_mix
        vec3 a = fold * clamp(2.0 * fold_mix, 0.0, 1.0), b = orig * clamp(2.0 - 2.0 * fold_mix, 0.0, 1.0);
        return shape == 1 ? 1.0 - (1.0 - a) * (1.0 - b) : max(a, b);
    }
    return mix(orig, fold, k_mix_weight(k, aspect, fold, orig));
}

// ------------------------------------------------------------------ entry point
// (probes in tests/ define KALEIDO_NO_MAIN and write their own mainImage)
#ifndef KALEIDO_NO_MAIN
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 R = iResolution.xy;
    vec2 src = iChannelResolution[0].xy;
    float time = iTime * time_scale;
    KMap k = kaleido_map(fragCoord, R, src, time);
    // derivatives must be taken in uniform control flow, so sample before any branch
    vec3 c = k_sample(k.uv, src, calm_soften * k.m);
    c = hue_rotate(c, k.hue);
    c = k_grade(c, k.m_tone, fragCoord, R);
    vec3 orig = texture(iChannel0, fragCoord / R).rgb;
    vec3 outc = linear_to_srgb(c);
    if (K_SRGB_TEXTURE) orig = linear_to_srgb(orig);
    fragColor = vec4(k_mix(k, R.x / R.y, outc, orig), 1.0);
}
#endif

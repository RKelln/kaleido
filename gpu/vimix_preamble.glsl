// SPDX-License-Identifier: GPL-3.0-or-later  (copied from Vimix, (c) Bruno Herbelin; not under this repo's MIT licence)
// Vimix's custom-filter preamble and footer, extracted verbatim from vimix src/Filter/ImageFilter.cpp
// (master f9f7e60, 0.9.3-36). gpu/harness.py builds a program as HEADER + shader + FOOTER, exactly as Vimix does.
// Regenerate if Vimix changes it, then re-run the parity tests.
//@@HEADER
#version 330 core
out vec4 FragColor;
in vec4 vertexColor;
in vec2 vertexUV;
vec3 iChannelResolution[2];
uniform mat4      iTransform;
uniform vec3      iResolution;
uniform sampler2D iChannel0;
uniform sampler2D iChannel1;
uniform float     iTime;
uniform float     iTimeDelta;
uniform int       iFrame;
uniform vec4      iDate;
uniform vec4      iMouse;
//@@FOOTER
void main() {
    iChannelResolution[0] = vec3(textureSize(iChannel0, 0), 0.f);
    iChannelResolution[1] = vec3(textureSize(iChannel1, 0), 0.f);
    vec4 texcoord = iTransform * vec4(vertexUV.x, vertexUV.y, 0.0, 1.0);
    mainImage( FragColor, texcoord.xy * iResolution.xy );
}

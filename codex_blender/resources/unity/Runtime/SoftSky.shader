Shader "FrameStudio/Soft Sky"
{
    Properties { _Tint ("Shot background", Color) = (1,1,1,1) }
    SubShader
    {
        Tags { "Queue"="Background" "RenderType"="Background" "PreviewType"="Skybox" }
        Cull Off ZWrite Off
        Pass
        {
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            half4 _Tint;
            struct Output { float4 position : SV_POSITION; float4 screen : TEXCOORD0; };
            Output Vert(float3 position : POSITION)
            {
                Output o;
                VertexPositionInputs vertex = GetVertexPositionInputs(position);
                o.position = vertex.positionCS;
                o.screen = vertex.positionNDC;
                return o;
            }
            half4 Frag(Output i) : SV_Target
            {
                // Screen space keeps the gradient visible with narrow lenses and orthographic shots.
                float y = i.screen.y / i.screen.w;
                half brightness = max(_Tint.r, max(_Tint.g, _Tint.b));
                half blue = smoothstep(.01, .2, _Tint.b - _Tint.r);
                half3 horizon = lerp(_Tint.rgb, half3(1,.96,.83), .32 * brightness);
                half3 sky = lerp(_Tint.rgb, half3(.23,.67,1) * brightness, .64 * blue);
                half3 color = lerp(horizon, sky, smoothstep(.43, 1, y));
                return half4(lerp(_Tint.rgb, color, smoothstep(0, .43, y)), 1);
            }
            ENDHLSL
        }
    }
}

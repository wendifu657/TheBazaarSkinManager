using System;
using System.IO;
using Spine;

namespace BazaarSkinManager.TheBazaar
{
    // Shared by the game and the offline portrait renderer. Output coordinates
    // stay in skeleton units until the renderer applies the portrait camera.
    internal sealed class PortraitGeometry
    {
        internal delegate void Emit(float[] xy, float[] uv, int vertices, int[] indices,
            int count, float red, float green, float blue, float alpha);
        private static readonly int[] Quad = { 0, 1, 2, 2, 3, 0 };
        private static readonly float[] Outline = {
            83,94, 89,85, 110,73, 136,64, 195,48, 220,45, 240,44,
            269,46, 305,51, 339,61, 371,71, 393,85, 397,94, 397,309,
            392,315, 88,315, 83,309
        };
        private readonly SkeletonClipping internalMask = new SkeletonClipping();
        private float[] xy = new float[8];

        // One convex arch. Classify each original vertex once and clip only
        // boundary triangles. Adjacent triangles keep shared interior vertices.
        private struct Vertex
        {
            public float X,Y,U,V;
            public Vertex(float x,float y,float u,float v) { X=x; Y=y; U=u; V=v; }
            public Vertex Towards(Vertex b, float t)
            {
                return new Vertex(X+t*(b.X-X), Y+t*(b.Y-Y), U+t*(b.U-U), V+t*(b.V-V));
            }
        }

        private struct Plane
        {
            public float X,Y,C;
            public float Distance(float x,float y) { return x*X + y*Y + C; }
        }

        private readonly Plane[] planes = new Plane[Outline.Length/2];
        private readonly Vertex[] first = new Vertex[32], second = new Vertex[32];
        private int[] codes = new int[256], mapping = new int[256], output = new int[2048];
        private float[] pos = new float[1024], tex = new float[1024];
        private int used, elements;
        private float minX,maxX,minY,maxY;

        internal PortraitGeometry(float cx, float cy, float span)
        {
            if (!(span > 0 && span < 1000000 && Math.Abs(cx) < 1000000 && Math.Abs(cy) < 1000000))
                throw new InvalidDataException("Invalid portrait camera");
            const float units = 1024 * .36593f;
            minX = cx + span*((83-53.1f)/units-.5f);
            maxX = cx + span*((397-53.1f)/units-.5f);
            minY = cy + span*(.5f-(315+9.28f)/units);
            maxY = cy + span*(.5f-(44+9.28f)/units);
            for (int i=0; i<Outline.Length; i+=2)
            {
                int j = (i+2)%Outline.Length;
                float x = cx + span*((Outline[i]-53.1f)/units-.5f);
                float y = cy + span*(.5f-(Outline[i+1]+9.28f)/units);
                float a = Outline[i+1]-Outline[j+1], b = Outline[i]-Outline[j];
                planes[i/2] = new Plane { X=a, Y=b, C=-a*x-b*y };
            }
        }

        private int Save(Vertex v)
        {
            if (used*2 >= pos.Length)
            {
                Array.Resize(ref pos, pos.Length*2);
                Array.Resize(ref tex, pos.Length);
            }
            pos[used*2]=v.X; pos[used*2+1]=v.Y;
            tex[used*2]=v.U; tex[used*2+1]=v.V;
            return used++;
        }

        private void Triangle(int a,int b,int c)
        {
            if (elements+3>output.Length) Array.Resize(ref output,output.Length*2);
            output[elements++]=a; output[elements++]=b; output[elements++]=c;
        }

        private static Vertex Read(float[] p,float[] uv,int i)
        {
            return new Vertex(p[2*i],p[2*i+1],uv[2*i],uv[2*i+1]);
        }

        private void Boundary(int code)
        {
            Vertex[] input=first, target=second;
            int n=3;
            for (int k=0;code!=0;k++,code>>=1)
            {
                if ((code&1)==0) continue;
                Plane plane=planes[k];
                Vertex prev=input[n-1];
                float d=plane.Distance(prev.X,prev.Y);
                int written=0;
                for(int i=0;i<n;i++)
                {
                    Vertex curr=input[i];
                    float e=plane.Distance(curr.X,curr.Y);
                    if ((d<0)!=(e<0)) target[written++]=prev.Towards(curr,d/(d-e));
                    if (e>=0) target[written++]=curr;
                    prev=curr; d=e;
                }
                if (written<3) return;
                n=written;
                var swap=input; input=target; target=swap;
            }
            int start=Save(input[0]);
            for(int i=1;i<n;i++) Save(input[i]);
            for(int i=2;i<n;i++) Triangle(start,start+i-1,start+i);
        }

        private void Clip(float[] p, float[] uv, int vertices, int[] indices, int count,
            float r,float g,float b,float a,Emit emit)
        {
            if (vertices==0) return;
            if (vertices>codes.Length) { codes=new int[vertices*2]; mapping=new int[vertices*2]; }
            float x0=p[0],x1=p[0],y0=p[1],y1=p[1];
            for (int i=2;i<vertices*2;i+=2)
            {
                float x=p[i],y=p[i+1];
                if(x<x0)x0=x; if(x>x1)x1=x;
                if(y<y0)y0=y; if(y>y1)y1=y;
            }
            if (x0>=maxX || y0>=maxY || x1<=minX || y1<=minY) return;
            int test=0;
            for(int k=0;k<planes.Length;k++)
            {
                var plane=planes[k];
                if(plane.Distance(plane.X>=0?x1:x0,plane.Y>=0?y1:y0)<0) return;
                if(plane.Distance(plane.X>=0?x0:x1,plane.Y>=0?y0:y1)<0) test|=1<<k;
            }
            if (test==0) { emit(p,uv,vertices,indices,count,r,g,b,a); return; }
            Array.Clear(codes,0,vertices);
            for(int k=0;test!=0;k++,test>>=1)
            {
                if((test&1)==0) continue;
                var plane=planes[k];
                for(int i=0;i<vertices;i++)
                    if(plane.Distance(p[2*i],p[2*i+1])<0) codes[i]|=1<<k;
            }
            used=elements=0;
            for(int i=0;i<vertices;i++)
                if(codes[i]==0) mapping[i]=Save(Read(p,uv,i));
            for(int j=0;j<count;j+=3)
            {
                int u=indices[j],v=indices[j+1],w=indices[j+2];
                if((codes[u]&codes[v]&codes[w])!=0) continue;
                int code=codes[u]|codes[v]|codes[w];
                if(code==0) { Triangle(mapping[u],mapping[v],mapping[w]); continue; }
                first[0]=Read(p,uv,u); first[1]=Read(p,uv,v); first[2]=Read(p,uv,w);
                Boundary(code);
            }
            if (elements>0) emit(pos,tex,used,output,elements,r,g,b,a);
        }

        internal void Draw(Skeleton skeleton, Emit emit)
        {
            var order = skeleton.DrawOrder;
            for (int i = 0; i < order.Count; i++)
            {
                var slot = order.Items[i];
                if (slot.Bone.Active && slot.A > .003f)
                {
                    if (slot.Attachment is ClippingAttachment mask)
                        internalMask.ClipStart(slot, mask);
                    else if (slot.Attachment is RegionAttachment r && r.A > .003f)
                    {
                        r.ComputeWorldVertices(slot, xy, 0, 2);
                        DrawPart(slot, r.UVs, Quad, r.R, r.G, r.B, r.A, emit);
                    }
                    else if (slot.Attachment is MeshAttachment m && m.A > .003f)
                    {
                        if (xy.Length < m.WorldVerticesLength) xy = new float[m.WorldVerticesLength];
                        m.ComputeWorldVertices(slot, xy);
                        DrawPart(slot, m.UVs, m.Triangles, m.R, m.G, m.B, m.A, emit);
                    }
                }
                internalMask.ClipEnd(slot);
            }
            internalMask.ClipEnd();
        }

        private void DrawPart(Slot slot, float[] uv, int[] indices, float r, float g,
            float b, float a, Emit emit)
        {
            if (uv == null || indices.Length == 0) return;
            int count = indices.Length;
            int vertices = uv.Length / 2;
            float[] positions = xy;
            if (internalMask.IsClipping)
            {
                internalMask.ClipTriangles(xy, indices, count, uv);
                positions = internalMask.ClippedVertices.Items;
                vertices = internalMask.ClippedVertices.Count/2;
                indices = internalMask.ClippedTriangles.Items;
                uv = internalMask.ClippedUVs.Items;
                count = internalMask.ClippedTriangles.Count;
                if (count == 0) return;
            }
            Clip(positions,uv,vertices,indices,count,r*slot.R,g*slot.G,b*slot.B,a*slot.A,emit);
        }
    }
}

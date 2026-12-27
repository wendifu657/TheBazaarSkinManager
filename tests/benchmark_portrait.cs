using System;
using System.IO;
using Spine;
using BazaarSkinManager.TheBazaar;

class Bench {
    class Loader : TextureLoader {
    public void Load(AtlasPage page,string path) {}
    public void Unload(object texture) {}
    }
    public static void Main(string[] args) {
        System.Reflection.Assembly.LoadFrom(args[0]);
        Run(args);
    }
    static int count;
    static void Collect(float[] xy,float[] uv,int n,int[] indices,int length,float r,float g,float b,float a) {
        count += n;
        if (count > 65534) throw new Exception("Too many vertices");
        for(int j=0;j<length;j++) if(indices[j]>=n) throw new Exception("Invalid indices");
    }
    [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
    static void Run(string[] args) {
        SkeletonData data;
        using(var file=File.OpenText(args[2]))
            data=new SkeletonJson(new Atlas(file,Path.GetDirectoryName(args[2]),new Loader())).ReadSkeletonData(args[1]);
        var geo=new PortraitGeometry(float.Parse(args[4]),float.Parse(args[5]),float.Parse(args[6]));
        var rig=new Skeleton(data);
        var state=new AnimationState(new AnimationStateData(data));
        state.SetAnimation(0,args[3],true);
        PortraitGeometry.Emit sink=Collect;
        long start=0,mem=0;
        int max=0,empty=0;
        for(int i=-100;i<300;i++) {
            if(i==0){start=DateTime.UtcNow.Ticks;mem=GC.GetAllocatedBytesForCurrentThread();}
            count=0;
            state.Update(1f/30);
            rig.Update(1f/30);
            state.Apply(rig);
            rig.UpdateWorldTransform(Skeleton.Physics.Update);
            geo.Draw(rig,sink);
            max=Math.Max(max,count);
            if(count==0)empty++;
        }
        double dt=(DateTime.UtcNow.Ticks-start)/3000000.0;
        long bytes=(GC.GetAllocatedBytesForCurrentThread()-mem)/300;
        Console.WriteLine("ms="+dt.ToString("F3")+" alloc="+bytes+" peak="+max+" blank="+empty);
    }
}

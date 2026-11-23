using System;
using System.Linq;
using ACadSharp.Entities;
using CSMath;

namespace Pykhang.CadPdf;

internal static class CadGeometry
{
    // ACadSharp 3.6.51 transforms image basis vectors as positions, adding translation.
    // A vector must only receive the linear part of the affine transform.
    public static void Transform(Entity entity, Transform transform)
    {
        if (entity is CadWipeoutBase image)
        {
            XYZ zero = transform.ApplyTransform(XYZ.Zero);
            image.InsertPoint = transform.ApplyTransform(image.InsertPoint);
            image.UVector = transform.ApplyTransform(image.UVector) - zero;
            image.VVector = transform.ApplyTransform(image.VVector) - zero;
        }
        else entity.ApplyTransform(transform);
    }

    public static void Translate(Entity entity, XYZ delta) => Transform(entity, CSMath.Transform.CreateTranslation(delta));
    public static void Scale(Entity entity, XYZ scale) => Transform(entity, CSMath.Transform.CreateScaling(scale));

    public static BoundingBox Bounds(Entity entity)
    {
        if (!(entity is CadWipeoutBase image)) return entity.GetBoundingBox();
        // Clip vertices are in pixel coordinates; convert them with the image basis.
        var points = image.ClipBoundaryVertices.Select(p => image.InsertPoint + image.UVector*p.X + image.VVector*p.Y).ToList();
        if (points.Count == 0)
        {
            points.Add(image.InsertPoint);
            points.Add(image.InsertPoint + image.UVector*image.Size.X + image.VVector*image.Size.Y);
        }
        return new BoundingBox(new XYZ(points.Min(p=>p.X),points.Min(p=>p.Y),points.Min(p=>p.Z)),
            new XYZ(points.Max(p=>p.X),points.Max(p=>p.Y),points.Max(p=>p.Z)));
    }
}

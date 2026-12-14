declare module "ffprobe-static" {
  const ffprobeStatic: { path: string };
  export default ffprobeStatic;
}

declare module "flubber" {
  export interface FlubberOptions {
    maxSegmentLength?: number;
    string?: boolean;
  }
  const flubber: {
    interpolate(
      fromShape: string,
      toShape: string,
      options?: FlubberOptions
    ): (t: number) => string;
  };
  export default flubber;
}

declare module "svg-path-properties" {
  export interface PathPoint {
    x: number;
    y: number;
  }
  export interface SvgPathPropertiesInstance {
    getTotalLength(): number;
    getPointAtLength(fractionLength: number): PathPoint;
    getTangentAtLength(fractionLength: number): PathPoint;
    getPropertiesAtLength(fractionLength: number): {
      x: number;
      y: number;
      tangentX: number;
      tangentY: number;
    };
  }
  export class svgPathProperties implements SvgPathPropertiesInstance {
    constructor(svgPath: string);
    getTotalLength(): number;
    getPointAtLength(fractionLength: number): PathPoint;
    getTangentAtLength(fractionLength: number): PathPoint;
    getPropertiesAtLength(fractionLength: number): {
      x: number;
      y: number;
      tangentX: number;
      tangentY: number;
    };
  }
}

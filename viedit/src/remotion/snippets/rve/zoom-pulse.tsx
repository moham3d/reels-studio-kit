import React from "react";
import { Img } from "remotion";
interface ZoomPulseProps {
  imageUrl?: string;
  duration?: number;
  minScale?: number;
  maxScale?: number;
}

export const ZoomPulse: React.FC<any> = ({
  imageUrl = "https://images.pexels.com/photos/1726310/pexels-photo-1726310.jpeg?auto=compress&cs=tinysrgb&w=1260&h=750&dpr=2",
  duration = 4,
  minScale = 1,
  maxScale = 1.1,
}) => {
  return (
    <div
      style={{
        flex: 1,
        display: "flex",
        justifyContent: "center",
        alignItems: "center",
        backgroundColor: "black",
        overflow: "hidden",
      }}
    >
      <Img
        src={imageUrl}
        
        alt="Zoom Pulse"
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          animation: `zoomPulse ${duration}s ease-in-out infinite`,
        }}
      />
      <style dangerouslySetInnerHTML={{ __html: `
        @keyframes zoomPulse {
          0%,
          100% {
            transform: scale(${minScale});
          }
          50% {
            transform: scale(${maxScale});
          }
        }
      ` }} />
    </div>
  );
};

export default ZoomPulse;

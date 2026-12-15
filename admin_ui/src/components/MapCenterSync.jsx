import { useEffect, useRef } from 'react';
import { useMap } from 'react-leaflet';

/**
 * Moves an already-open map to `center` when it changes after the map opened: `MapContainer` reads its `center`
 * only once, and the admin's map centre (useMapCenter) can arrive after the map is on screen. Nothing happens while
 * the centre stays the one the map opened at (or last moved to); the zoom is kept.
 */
const MapCenterSync = ({ center }) => {
  const map = useMap();
  const [latitude, longitude] = center;
  const shown = useRef([latitude, longitude]);
  useEffect(() => {
    if (shown.current[0] === latitude && shown.current[1] === longitude) return;
    shown.current = [latitude, longitude];
    map.setView([latitude, longitude], map.getZoom());
  }, [map, latitude, longitude]);
  return null;
};

export default MapCenterSync;

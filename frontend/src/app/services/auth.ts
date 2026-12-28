import { Injectable } from '@angular/core';
import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';

export const PRODUCTION_API_URL = 'https://sistemacasacoca-production.up.railway.app';

/**
 * Formatea una fecha ISO/Date a YYYY-MM-DD en la zona horaria oficial de Bolivia (UTC-4).
 */
export function fechaBoliviaYYYYMMDD(fechaInput?: string | Date | null): string {
  const fecha = fechaInput ? new Date(fechaInput) : new Date();
  if (isNaN(fecha.getTime())) return '';
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'America/La_Paz',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(fecha);
  } catch {
    const boliviaMs = fecha.getTime() - 4 * 60 * 60 * 1000;
    return new Date(boliviaMs).toISOString().slice(0, 10);
  }
}

export function obtenerBaseUrl(): string {
  if (typeof window !== 'undefined') {
    const host = window.location.host;
    const hostname = window.location.hostname;
    // Si se accede a través de un túnel público de desarrollo (Dev Tunnels / Codespaces)
    if (host.includes('-4200.')) {
      return `${window.location.protocol}//${host.replace('-4200.', '-8000.')}`;
    }
    // Si se ejecuta en entorno local de desarrollo
    if (hostname === 'localhost' || hostname === '127.0.0.1') {
      return 'http://127.0.0.1:8000';
    }
    // En producción (Cloudflare Pages / dominio propio) apunta a Railway
    return PRODUCTION_API_URL;
  }
  return PRODUCTION_API_URL;
}

@Injectable({
  providedIn: 'root',
})
export class AuthService {
  private get baseUrl(): string {
    return obtenerBaseUrl();
  }
  private get authUrl(): string {
    return `${this.baseUrl}/api/auth`;
  }
  private TOKEN_KEY = 'sistema_tienda_token';
  private USER_KEY = 'sistema_tienda_usuario';
  private REMEMBER_KEY = 'sistema_tienda_recordar_username';

  constructor(private http: HttpClient) {}

  /**
   * Envía credenciales en formato OAuth2PasswordRequestForm al backend de FastAPI
   */
  login(username: string, password: string): Observable<any> {
    const body = new HttpParams().set('username', username).set('password', password);
    const headers = new HttpHeaders({
      'Content-Type': 'application/x-www-form-urlencoded',
    });
    return this.http.post(`${this.authUrl}/login`, body.toString(), { headers });
  }

  /**
   * Verifica la conexión en tiempo real con el backend en Python y Supabase
   */
  verificarEstadoServidor(): Observable<any> {
    return this.http.get(`${this.baseUrl}/api/health`);
  }

  guardarSesion(token: string, usuario: any): void {
    localStorage.setItem(this.TOKEN_KEY, token);
    localStorage.setItem(this.USER_KEY, JSON.stringify(usuario));
    localStorage.setItem('token', token);
    localStorage.setItem('usuario', JSON.stringify(usuario));
  }

  obtenerToken(): string | null {
    return localStorage.getItem(this.TOKEN_KEY) || localStorage.getItem('token');
  }

  obtenerUsuario(): any {
    const raw = localStorage.getItem(this.USER_KEY) || localStorage.getItem('usuario');
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }

  guardarUsuarioRecordado(username: string): void {
    localStorage.setItem(this.REMEMBER_KEY, username);
  }

  obtenerUsuarioRecordado(): string {
    return localStorage.getItem(this.REMEMBER_KEY) || '';
  }

  limpiarUsuarioRecordado(): void {
    localStorage.removeItem(this.REMEMBER_KEY);
  }

  cerrarSesion(): void {
    localStorage.removeItem(this.TOKEN_KEY);
    localStorage.removeItem(this.USER_KEY);
    localStorage.removeItem('token');
    localStorage.removeItem('usuario');
  }

  estaAutenticado(): boolean {
    const token = this.obtenerToken();
    const usuario = this.obtenerUsuario();
    if (!token || !usuario) return false;

    try {
      const partes = token.split('.');
      if (partes.length === 3) {
        const base64 = partes[1].replace(/-/g, '+').replace(/_/g, '/');
        const payload = JSON.parse(atob(base64));
        if (payload?.exp && Date.now() >= payload.exp * 1000) {
          this.cerrarSesion();
          return false;
        }
      }
    } catch {
      this.cerrarSesion();
      return false;
    }
    return true;
  }

  obtenerRol(): string | null {
    const usuario = this.obtenerUsuario();
    return usuario?.rol?.nombre || null;
  }
}

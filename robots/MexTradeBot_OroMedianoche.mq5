//+------------------------------------------------------------------+
//| MexTradeBot_OroMedianoche.mq5                                    |
//| Estrategia "oro a medianoche" (reel HobbieCode, 31 oct 2026).    |
//| Ver docs/estrategia-oro-medianoche-hobbiecode.md                 |
//|                                                                  |
//| REGLAS (grafico H1 de oro, sin indicadores):                     |
//|  1. A las 00:00 de Barcelona (Europe/Madrid, con su cambio de    |
//|     horario) se toma el maximo del dia anterior (PDH).           |
//|  2. Se coloca un BUY STOP exactamente en el PDH. Si el precio ya |
//|     esta en el PDH o arriba, ese dia no se opera.                |
//|  3. La orden vive 9 h (hasta las 09:00 de Barcelona). Cada dia   |
//|     se cancela la anterior y se recalcula, haya o no operacion.  |
//|  4. Si entra, se cierra 7 h despues de la entrada.               |
//|  5. SIN stop loss ni take profit normales (decision de Ricardo). |
//|     Solo un STOP DE EMERGENCIA ancho (InpStopEmergenciaPct), un  |
//|     seguro contra huecos; 0 = sin ningun stop.                   |
//|                                                                  |
//| La hora de Barcelona se saca de TimeGMT() con las reglas de      |
//| horario de verano de la UE, asi no depende del reloj del broker. |
//| Magic propio: no toca las ordenes de MexTradeBot_SeguidorSMC.    |
//| Backtest H1 (sin stop, spread 0.3, 2010-2026): PF 1.27, pero es  |
//| probable que sea el alza del oro, no ventaja propia.             |
//+------------------------------------------------------------------+
#property copyright "MexTradeBot"
#property version   "1.00"
#property strict

#include <Trade\Trade.mqh>

input double InpLote             = 0.01;     // lote fijo
input long   InpMagic            = 20261031; // magic propio
input int    InpHorasOrden       = 9;        // vida de la orden pendiente
input int    InpHorasPosicion    = 7;        // cierre despues de la entrada
input int    InpMinVelasDia      = 12;       // velas H1 minimas del dia previo
input double InpStopEmergenciaPct= 2.0;      // % bajo la entrada; 0 = sin stop
input double InpBreakevenPct     = 0.0;     // % a favor para mover el stop a la entrada; 0 = sin breakeven

CTrade   trade;
string   gVarDia;   // ultimo dia de Barcelona ya procesado (sobrevive reinicios)

//--- ultimo domingo de un mes (31 dias: marzo y octubre) a las 01:00 UTC
datetime UltimoDomingo(int anio, int mes)
  {
   MqlDateTime d;
   d.year=anio; d.mon=mes; d.day=31; d.hour=1; d.min=0; d.sec=0;
   datetime t=StructToTime(d);
   TimeToStruct(t,d);
   return t-(datetime)(d.day_of_week*86400);
  }

//--- segundos que Barcelona va por delante de GMT en ese instante
long OffsetBarcelona(datetime gmt)
  {
   MqlDateTime d;
   TimeToStruct(gmt,d);
   bool verano=(gmt>=UltimoDomingo(d.year,3) && gmt<UltimoDomingo(d.year,10));
   return verano ? 7200 : 3600;
  }

//--- segundos que el servidor va por delante de GMT (redondeado a la hora)
long OffsetServidor()
  {
   return (long)MathRound((double)(TimeTradeServer()-TimeGMT())/3600.0)*3600;
  }

datetime AHoraBarcelona(datetime gmt) { return gmt+(datetime)OffsetBarcelona(gmt); }

//--- tiempo de una vela (hora servidor) -> hora de Barcelona
datetime VelaABarcelona(datetime tServidor)
  {
   return AHoraBarcelona(tServidor-(datetime)OffsetServidor());
  }

bool EsNuestra(ulong ticket, bool posicion)
  {
   if(posicion) { if(!PositionSelectByTicket(ticket)) return false;
                  return PositionGetString(POSITION_SYMBOL)==_Symbol && PositionGetInteger(POSITION_MAGIC)==InpMagic; }
   if(!OrderSelect(ticket)) return false;
   return OrderGetString(ORDER_SYMBOL)==_Symbol && OrderGetInteger(ORDER_MAGIC)==InpMagic;
  }

void CancelarPendientes()
  {
   for(int i=OrdersTotal()-1;i>=0;i--)
     {
      ulong tk=OrderGetTicket(i);
      if(EsNuestra(tk,false)) trade.OrderDelete(tk);
     }
  }

void CerrarPorTiempo()
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong tk=PositionGetTicket(i);
      if(!EsNuestra(tk,true)) continue;
      if(TimeCurrent()-(datetime)PositionGetInteger(POSITION_TIME) >= InpHorasPosicion*3600)
         trade.PositionClose(tk);
     }
  }

double NormalizarLote(double lote)
  {
   double paso=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   double mn=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double mx=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX);
   lote=MathFloor(lote/paso)*paso;
   return MathMin(MathMax(lote,mn),mx);
  }

//--- true = el dia queda atendido (operara o no); false = faltaron velas, se reintenta en 5 s
bool ColocarOrdenDelDia(long diaHoy, int segundosDesdeMedianoche)
  {
   CancelarPendientes();

   MqlRates r[];
   if(CopyRates(_Symbol,PERIOD_H1,0,60,r)<=0) { Print("OroMedianoche: sin velas H1, reintento"); return false; }

   double pdh=0; int n=0;
   for(int i=0;i<ArraySize(r);i++)
     {
      if((long)(VelaABarcelona(r[i].time)/86400)!=diaHoy-1) continue;
      n++;
      if(r[i].high>pdh) pdh=r[i].high;
     }
   if(n<InpMinVelasDia) { PrintFormat("OroMedianoche: dia previo con %d velas (<%d), no se opera",n,InpMinVelasDia); return true; }

   int dg=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   pdh=NormalizeDouble(pdh,dg);
   double ask=SymbolInfoDouble(_Symbol,SYMBOL_ASK);
   double minDist=SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point;
   if(ask>=pdh || pdh-ask<minDist)
     { PrintFormat("OroMedianoche: ask %.2f ya en/sobre el PDH %.2f, hoy no se opera",ask,pdh); return true; }

   double sl=(InpStopEmergenciaPct>0) ? NormalizeDouble(pdh*(1.0-InpStopEmergenciaPct/100.0),dg) : 0;
   datetime expira=TimeCurrent()+InpHorasOrden*3600-segundosDesdeMedianoche;
   trade.SetExpertMagicNumber(InpMagic);
   if(!trade.BuyStop(NormalizarLote(InpLote),pdh,_Symbol,sl,0,ORDER_TIME_SPECIFIED,expira,"OroMedianoche"))
      PrintFormat("OroMedianoche: BuyStop fallo (%d) %s",trade.ResultRetcode(),trade.ResultRetcodeDescription());
   else
      PrintFormat("OroMedianoche: BuyStop en PDH %.2f, stop emergencia %.2f, expira %s",pdh,sl,TimeToString(expira));
   return true;
  }

//--- breakeven: cuando el precio sube InpBreakevenPct % sobre la entrada, el stop pasa a la entrada
void Breakeven()
  {
   if(InpBreakevenPct<=0) return;
   double bid=SymbolInfoDouble(_Symbol,SYMBOL_BID);
   int dg=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong tk=PositionGetTicket(i);
      if(!EsNuestra(tk,true)) continue;
      double entrada=PositionGetDouble(POSITION_PRICE_OPEN);
      double sl=PositionGetDouble(POSITION_SL);
      if(sl>=entrada && sl>0) continue;                       // ya esta en breakeven
      if(bid<entrada*(1.0+InpBreakevenPct/100.0)) continue;   // aun no llega al disparador
      if(!trade.PositionModify(tk,NormalizeDouble(entrada,dg),PositionGetDouble(POSITION_TP)))
         PrintFormat("OroMedianoche: breakeven fallo (%d)",trade.ResultRetcode());
     }
  }

void Ciclo()
  {
   CerrarPorTiempo();
   Breakeven();

   datetime ahoraG=TimeGMT();
   datetime bcn=AHoraBarcelona(ahoraG);
   MqlDateTime m;
   TimeToStruct(bcn,m);
   if(m.hour!=0) return;                       // solo en la hora 00:xx de Barcelona

   long dia=(long)(bcn/86400);
   if(GlobalVariableCheck(gVarDia) && (long)GlobalVariableGet(gVarDia)==dia) return;

   if(ColocarOrdenDelDia(dia,m.min*60+m.sec))
      GlobalVariableSet(gVarDia,(double)dia);  // un dia atendido no se repite (sobrevive reinicios)
  }

int OnInit()
  {
   if(_Period!=PERIOD_H1) Print("OroMedianoche: ojo, la estrategia es de H1 (el grafico no afecta al calculo)");
   gVarDia="OroMedianoche_"+_Symbol+"_"+IntegerToString(InpMagic)+"_dia";
   trade.SetExpertMagicNumber(InpMagic);
   EventSetTimer(5);
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason) { EventKillTimer(); }
void OnTick()  { Ciclo(); }
void OnTimer() { Ciclo(); }

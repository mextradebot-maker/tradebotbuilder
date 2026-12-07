//+------------------------------------------------------------------+
//| MexTradeBot_SeguidorSMC.mq5                                      |
//| MexTradeBot — motor SMC propio (Order Blocks + FVG + liquidez)   |
//|                                                                    |
//| Este EA NO reimplementa la deteccion SMC en MQL5 -- en cada vela  |
//| nueva le pregunta a /api/setups (el motor Python ya validado, ver |
//| tradebotbuilder/motor_smc y backtesting/) si hay un setup activo, |
//| y opera exactamente lo que responda. Cualquier mejora al motor se |
//| refleja aqui sin tocar este archivo. Ver docs/manual-tecnico-     |
//| interno.md Seccion 7.1 para la decision Opcion A vs Opcion B.     |
//|                                                                    |
//| Opera solo setups_confirmados -- /api/setups (con InpTemporalidad) |
//| responde con el motor SMC v2: confirmado = cumple las reglas R1-R6 |
//| (ver api/setups.py). Si la API responde sin ese campo (version     |
//| vieja), este EA no opera -- mas seguro que asumir el setup crudo   |
//| sin confirmar.                                                     |
//|                                                                    |
//| RIESGO (v1.11, reglas de Ricardo 29 sep 2026): 2% por operacion   |
//| (el servidor lo topa en 2%: si ni el lote minimo cabe, no abre).  |
//| Swing (S) y Swing (M) abren SIN SL (aguantan el drawdown); su     |
//| tamano usa el stop del motor solo como referencia de distancia.   |
//| CIERRE FORZADO (v1.12): toda posicion de este EA (todas las       |
//| temporalidades) se cierra si su perdida flotante llega al 3% del  |
//| capital. En Swing S/M es el unico freno; en el resto, un seguro   |
//| contra huecos de precio/deslizamiento.                            |
//|                                                                    |
//| BREAKEVEN ESCALONADO (v1.13, regla de Ricardo 29 sep 2026): el SL |
//| va 1R detras del precio -- a 1R pasa a la entrada, a 1.5R a +0.5R,|
//| a 2R a +1R; el TP del motor no cambia. R = distancia del SL       |
//| original (se guarda en una variable global de la terminal).       |
//| TRAILING POR ESTRUCTURA (v1.15, curso L44 "cadena de demanda"):   |
//| desde 2R el SL sube a debajo de cada nuevo minimo mas alto (en    |
//| venta, arriba de cada nuevo maximo mas bajo) de InpTF, si queda   |
//| mejor que el escalon; nunca baja.                                 |
//| OJO: backtesting/backtest.py NO simula esta gestion todavia.      |
//| SWING EXPRESS A MERCADO (v1.23, revision final 6 nov 2026): el     |
//| modo Master acepta ordenes "estrategia":"swing_express" -- entran |
//| a mercado (TRADE_ACTION_DEAL), sin SL/TP, sin pasar por el chequeo |
//| de geometria (entrada==stop a proposito, Swing Express no tiene   |
//| SL real). CerrarTodoMaster/CountPositions/CountOrdenesPendientes   |
//| filtran ademas por _Symbol (ver InpEstrategia) para no tocar otra  |
//| estrategia en otro simbolo con el mismo InpMagicNumber.            |
//| VELA DE MEDIANOCHE (v1.24, 7 nov 2026): el modo Master acepta      |
//| ordenes "estrategia":"vela_medianoche" -- BUY STOP (solo compra;   |
//| el nivel lo manda el Master, este EA no calcula PDH) cuyo          |
//| vencimiento NO es InpVelasExpiracion velas sino las 9h de la       |
//| medianoche de Barcelona (hora de verano UE, cambio automatico via  |
//| OffsetBarcelona/UltimoDomingo -- mismo calculo que                 |
//| MexTradeBot_OroMedianoche.mq5, portado aqui). A diferencia de      |
//| Swing (S)/(M), SI lleva su stop real (2% de emergencia) en la      |
//| orden. Sin TP ni breakeven/trailing (EsVelaMedianoche): sale por  |
//| el cierre de las 7h que ordena el Master o por el stop.            |
//| SWING SIN SL, SIEMPRE (v1.22, principio de Ricardo 30 oct 2026):  |
//| Swing (S)/(M) no llevan stop loss ni al abrir ni despues -- se     |
//| retira la escalera/trailing que la v1.17 (regla 5, 2 oct) les      |
//| ponia. Su salida: TP del motor, cierre forzado -3% y el cierre     |
//| ordenado por el Master. Exclusivo de Swing: el resto no cambia.    |
//| ENTRADA A MERCADO EN DIARIO (v1.27, 25 nov 2026): si el servidor   |
//| manda modo_entrada="mercado" (hoy solo Diario) el robot entra al   |
//| precio actual con el mismo stop y TP del setup, en vez de una orden|
//| limite que casi nunca se llenaba. Los lotes se reducen para que el |
//| riesgo en $ sea el planeado aunque el precio ya se alejara de la   |
//| entrada del setup; si el stop o el TP ya quedaron del lado         |
//| equivocado, la orden se rechaza. Swing (S)/(M) siguen en limite.   |
//| PULSO RESISTENTE (v1.26, 25 nov 2026): un fallo pasajero del       |
//| servidor (502/503/404/1003 de Cloudflare) se reintenta una vez a   |
//| los 3 s en vez de esperar un minuto, y el aviso trae un trozo de   |
//| la respuesta para saber quien la dio (API, proxy o Cloudflare).    |
//| SWING SIN CIERRE FORZADO (v1.25, decision de Ricardo 25 nov 2026):|
//| el -3% del capital era muy corto para Swing. Las posiciones de     |
//| Swing (S)/(M) del motor SMC ya NO se cierran por perdida maxima:   |
//| aguantan el drawdown hasta el TP (o el cierre que ordene el        |
//| Master). Sin SL ni cierre forzado, su unica cota es la liquidacion |
//| del broker. Swing Express conserva el freno (su comentario lleva   |
//| "-SE"): es su unica proteccion. Diario y el resto no cambian.      |
//| MONTO A OPERAR (v1.18, ficha de descarga 3 oct 2026): InpCapital  |
//| > 0 limita el capital al menor entre ese monto y el balance (lote,|
//| cierre forzado -3% y R de Swing). 0 = balance de la cuenta.       |
//| CONSULTA DIARIA EN SWING (v1.19, regla de Ricardo 6 oct 2026):    |
//| Swing (S)/(M) consultan /api/setups en cada vela D1, no solo al    |
//| abrir la semanal/mensual. Si el domingo habia una posicion abierta |
//| o la consulta fallo, la entrada vigente se toma al dia siguiente.  |
//| El analisis, la expiracion y el trailing siguen en InpTF.          |
//| REINTENTO (v1.16): si /api/setups falla por red o HTTP 5xx, se    |
//| reintenta cada 60s dentro de la misma vela.                       |
//|                                                                    |
//| AJUSTE DE PRECIO (v1.14): el motor usa las velas de XM; en        |
//| algunos simbolos el broker cotiza distinto (WTI: XM OILCash va    |
//| ~$3 arriba del futuro). La API manda el cierre de su ultima vela  |
//| 15m (ref_ts/ref_cierre); el EA compara con el cierre de SU broker |
//| en esa misma vela y recorre entrada/SL/TP por la diferencia. Si   |
//| la diferencia pasa de InpAjusteMaxPct, no opera (simbolo mal      |
//| elegido en el grafico).                                           |
//| Si el precio toca el TP antes de llenar la entrada, la orden      |
//| pendiente se cancela (igual que el backtest: "cancelado_tp").     |
//|                                                                    |
//| LICENCIA (v1.10): sin MTB_LICENSE_TOKEN valido no hay senales ni  |
//| ordenes. Cada consulta a /api/setups va firmada con el token y    |
//| antes de cada orden se pide autorizacion a /api/v1/auth, que      |
//| ademas devuelve los LOTES calculados con la regla unica del       |
//| servidor (conectividad/riesgo.py) -- este EA ya no calcula lotes. |
//| Token revocado/expirado/kill switch -> STANDBY LOCK: cancela sus  |
//| ordenes pendientes y no opera hasta que el servidor lo reautorice.|
//+------------------------------------------------------------------+
#property copyright "MexTradeBot"
#property version   "1.28"
#property strict

#define MTB_ROBOT_ID "seguidor-smc"   // id del robot en la licencia -- fijo, no editable por el cliente

//--- LICENCIA MASTER TRADER
input string MTB_LICENSE_TOKEN   = "";            // Token entregado por MexTradeBot (MTB-XXXXX-XXXXX-XXXXX-XXXXX)
input string InpAuthUrl          = "https://mextradebot.com.mx/api/v1/auth"; // Autorizacion + lotes

//--- MODO MASTER (v1.20): el servidor entrega la orden (ya con lotes y pasada por la compuerta de riesgo)
input bool   InpModoMaster       = false;         // true = no consulta /api/setups: pregunta al Master Trader cada pocos segundos
input string InpMasterUrl        = "https://mextradebot.com.mx/api/v1/master/pulso"; // Pulso del Master Trader
input int    InpPulsoSeg         = 5;             // Segundos entre preguntas (minimo 2)

//--- CONEXION AL MOTOR PROPIO
input string InpApiUrl           = "https://mextradebot.com.mx/api/setups"; // URL de /api/setups
input string InpSimboloConsulta  = "XAUUSD";      // Simbolo tal como lo espera la API (ver conectividad.SIMBOLOS)
input string InpTemporalidad     = "Intraday 1H"; // Scalping 15m / Scalping 30m / Intraday 1H / Intraday 4H / Intraday D / Swing (S) / Swing (M) (nombres viejos aceptados por la API)
input int    InpDiasHistorico    = 0;             // 0 = usa el default calibrado de la API para InpTemporalidad

//--- PARAMETROS DE OPERACION
input ENUM_TIMEFRAMES InpTF      = PERIOD_H1;     // Timeframe del disparo (nueva vela = nueva consulta)
input double InpCapital = 0; // Monto a operar (USD); 0 = balance de la cuenta
input double InpRiskPercent      = 2.0;          // Riesgo por operacion (%) -- maximo 2%, los lotes los calcula el servidor
input double InpRiskPercentSwing = 1.0;           // Swing (S)/(M): % provisional sobre la distancia del stop del motor (sin SL real)
input double InpTakeProfitR      = 2.0;           // Respaldo: TP en multiplos de R, solo si la API no manda "tp"
input int    InpVelasExpiracion  = 20;            // Velas que la orden pendiente espera antes de cancelarse
input double InpPerdidaMaxPct    = 3.0;           // Cierre forzado: perdida flotante maxima (% del capital)
input double InpAjusteMaxPct     = 5.0;           // Diferencia maxima broker vs motor (%) -- mas que esto = simbolo equivocado, no opera
input int    InpMagicNumber      = 20260828;      // Numero magico unico del EA
// ponytail: InpEstrategia es informativo (no se usa para filtrar); CountPositions/CountOrdenesPendientes/CerrarTodoMaster
// filtran por magic+_Symbol. Eso aisla instancias en simbolos distintos, pero NO separa Estructural de Swing Express si
// un alumno corriera ambas en el MISMO simbolo+temporalidad con el mismo InpMagicNumber -- la nomenclatura de licencia
// (spec 2026-11-06 Sec. 4.6: 1 licencia = 1 bot = 1 simbolo+temporalidad+estrategia) es la que evita ese choque en la
// practica. Si algun dia dos estrategias coexisten en el mismo simbolo+temporalidad, cada instancia necesitara su propio
// InpMagicNumber (derivado de la licencia); no se construye ese mecanismo ahora por ser fuera de alcance.
input string InpEstrategia       = "estructural"; // Estrategia de ESTA instancia (informativo: "estructural" | "vela_medianoche" | "swing_express")
input string InpComment          = "MTB-SMC";     // Comentario en operaciones

//--- ESTADO INTERNO
datetime g_ultima_vela = 0;
datetime g_reintento_en = 0;              // >0 = la consulta fallo por red/5xx; reintentar en esta misma vela
double   g_ultima_entrada_operada = 0;
bool     g_standby = false;               // true = licencia rechazada, no opera
string   g_master_orden_id = "";          // ultima orden del Master que este EA ya proceso (no repetirla)
string   g_master_cierre_id = "";         // ultimo cierre ordenado por el Master que este EA ya ejecuto
string   g_master_ack = "";               // confirmacion pendiente de mandar en el siguiente pulso (JSON)
long     g_ultimo_ticket = 0;             // ticket de la ultima orden pendiente colocada
datetime g_master_aviso = 0;              // ultimo aviso de error del pulso (para no llenar el log)

//+------------------------------------------------------------------+
//| INICIALIZACION                                                    |
//+------------------------------------------------------------------+
int OnInit()
{
   if(StringLen(InpApiUrl) == 0 || StringLen(InpAuthUrl) == 0)
   {
      Print("ERROR: InpApiUrl / InpAuthUrl vacio");
      return INIT_FAILED;
   }
   if(StringLen(MTB_LICENSE_TOKEN) == 0)
   {
      Print("BLOQUEO DE SEGURIDAD: falta MTB_LICENSE_TOKEN. Solicita tu token a MexTradeBot.");
      return INIT_FAILED;
   }
   ENUM_TIMEFRAMES tf_esperado;
   if(!TimeframeEsperado(InpTemporalidad, tf_esperado))
   {
      Print("ERROR: temporalidad desconocida '", InpTemporalidad, "'. Usa: Scalping 15m, Scalping 30m, Intraday 1H, Intraday 4H, Intraday D, Diario, Swing (S) o Swing (M).");
      return INIT_PARAMETERS_INCORRECT;
   }
   ENUM_TIMEFRAMES tf_grafico = (InpTF == PERIOD_CURRENT) ? (ENUM_TIMEFRAMES)Period() : InpTF;
   if(tf_esperado != tf_grafico)
   {
      Print("ERROR: la temporalidad '", InpTemporalidad, "' requiere InpTF = ", EnumToString(tf_esperado), " pero InpTF = ", EnumToString(InpTF), ". Ajusta InpTF o InpTemporalidad; el EA no inicia.");
      return INIT_PARAMETERS_INCORRECT;
   }
   Print("MexTradeBot_SeguidorSMC inicializado -- consultando ", InpApiUrl, " para ", InpSimboloConsulta, " (", InpTemporalidad, "), solo opera setups confirmados");
   Print("Licencia: cuenta ", AccountInfoInteger(ACCOUNT_LOGIN), " (", ModoCuenta(), "), robot ", MTB_ROBOT_ID);
   if(InpModoMaster)
   {
      if(!EventSetTimer(MathMax(2, InpPulsoSeg)))
      {
         Print("ERROR: no se pudo iniciar el temporizador del pulso");
         return INIT_FAILED;
      }
      Print("MODO MASTER: preguntando a ", InpMasterUrl, " cada ", MathMax(2, InpPulsoSeg), " s -- ya no consulta /api/setups");
   }
   Print("Monto a operar: ", DoubleToString(CapitalEfectivo(), 2), InpCapital > 0 ? " (menor entre InpCapital y el balance)" : " (balance de la cuenta)");
   Print("IMPORTANTE: agrega 'https://mextradebot.com.mx' (cubre ", InpApiUrl, " y ", InpAuthUrl, ") en Herramientas > Opciones > Expert Advisors > 'Permitir WebRequest para las URL siguientes', si no las consultas fallan.");
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
//| Timeframe que corresponde a cada temporalidad (canonicas + alias  |
//| viejos que la API sigue aceptando). false = nombre desconocido.   |
//+------------------------------------------------------------------+
bool TimeframeEsperado(string nombre, ENUM_TIMEFRAMES &tf)
{
   StringTrimLeft(nombre);
   StringTrimRight(nombre);
   if(nombre == "Scalping 15m" || nombre == "Scalping")                        tf = PERIOD_M15;
   else if(nombre == "Scalping 30m")                                            tf = PERIOD_M30;
   else if(nombre == "Intraday 1H" || nombre == "Intraday")                     tf = PERIOD_H1;
   else if(nombre == "Intraday 4H" || nombre == "Swing (H)" || nombre == "Swing") tf = PERIOD_H4;
   else if(nombre == "Intraday D")                                              tf = PERIOD_D1;
   else if(nombre == "Diario")                                                  tf = PERIOD_H1;
   else if(nombre == "Swing (S)")                                               tf = PERIOD_W1;
   else if(nombre == "Swing (M)")                                               tf = PERIOD_MN1;
   else return false;
   return true;
}

double CapitalEfectivo()
{
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   return InpCapital > 0 ? MathMin(InpCapital, balance) : balance;
}

bool EsSwingSM()
{
   ENUM_TIMEFRAMES tf;
   return TimeframeEsperado(InpTemporalidad, tf) && (tf == PERIOD_W1 || tf == PERIOD_MN1);
}

// v1.28 (decision de Ricardo 6 dic 2026): con un monto a operar de CAPITAL_SIN_STOP o mas (USD), NINGUNA estrategia lleva stop loss,
// ni stop de emergencia, ni cierre forzado -3 %, ni breakeven/trailing (que mueven el stop): solo el take profit y el cierre que
// ordene el Master. Por debajo de ese monto todo sigue como antes. Swing (S)/(M) ya era asi sin importar el monto.
#define CAPITAL_SIN_STOP 300.0
bool SinStop()
{
   return EsSwingSM() || CapitalEfectivo() >= CAPITAL_SIN_STOP;
}

// "Diario" es exclusiva de Vela de Medianoche (ver TimeframeEsperado); las demas estrategias nunca la usan
bool EsVelaMedianoche()
{
   string t = InpTemporalidad;
   StringTrimLeft(t);
   StringTrimRight(t);
   return t == "Diario";
}

//+------------------------------------------------------------------+
//| TICK PRINCIPAL                                                    |
//+------------------------------------------------------------------+
void OnTick()
{
   CerrarPorPerdidaMaxima(); // cada tick: el freno del -3% no espera a la vela
   MoverBreakeven();        // cada tick: el escalon se alcanza a mitad de vela
   CancelarOrdenesPorTP(); // cada tick: el TP se puede tocar a mitad de vela
   if(InpModoMaster) return; // modo Master: las ordenes llegan por OnTimer (MasterPulso), no por vela nueva

   // Solo procesar en vela nueva -- evita golpear la API en cada tick
   // Si la API fallo (502, timeout) se reintenta cada 60s en la misma vela: sin esto un
   // solo 502 al abrir la vela pierde la vela entera (en Swing W1, una semana).
   // Swing (S)/(M): se consulta cada dia (v1.19); el resto, en cada vela de InpTF
   datetime vela_actual = iTime(_Symbol, EsSwingSM() ? PERIOD_D1 : InpTF, 0);
   bool reintento = (g_reintento_en > 0 && vela_actual == g_ultima_vela);
   if(vela_actual == g_ultima_vela && !reintento) return;
   if(reintento && TimeCurrent() < g_reintento_en) return;
   g_ultima_vela = vela_actual;
   g_reintento_en = 0;

   CancelarOrdenesVencidas();

   if(CountPositions() > 0 || CountOrdenesPendientes() > 0) return; // ya hay algo abierto/pendiente de este EA

   string direccion;
   double entrada, stop, tp_api, ajuste;
   if(!ConsultarUltimoSetup(direccion, entrada, stop, tp_api, ajuste)) return;
   if(g_standby) return;

   // evita re-operar exactamente el mismo setup si ya se coloco antes (precio del motor, sin ajuste)
   if(MathAbs(entrada - g_ultima_entrada_operada) < _Point) return;
   double entrada_motor = entrada;
   entrada += ajuste;
   stop    += ajuste;
   if(tp_api > 0) tp_api += ajuste;

   double riesgo = MathAbs(entrada - stop);
   if(riesgo <= 0) return; // geometria invalida, no deberia pasar (ya filtrado por detectar_setups)

   // TP del motor si viene y esta del lado correcto; si no, respaldo con InpTakeProfitR
   bool tp_api_ok = (tp_api > 0) && ((direccion == "long") ? (tp_api > entrada) : (tp_api < entrada));
   double tp = tp_api_ok ? tp_api : ((direccion == "long") ? entrada + InpTakeProfitR * riesgo : entrada - InpTakeProfitR * riesgo);
   ENUM_ORDER_TYPE tipo = (direccion == "long") ? ORDER_TYPE_BUY_LIMIT : ORDER_TYPE_SELL_LIMIT;

   double lotes;
   if(!AutorizarOrden(direccion, entrada, stop, lotes)) return;

   // Swing (S)/(M): sin SL en la orden -- la salida la gestionan las reglas de swing
   double sl_orden = SinStop() ? 0.0 : stop;
   if(ColocarOrdenPendiente(tipo, entrada, sl_orden, tp, lotes))
      g_ultima_entrada_operada = entrada_motor;
}

//+------------------------------------------------------------------+
//| MODO MASTER (v1.20)                                               |
//| Un MQL5 no puede recibir mensajes: PREGUNTA. Cada InpPulsoSeg     |
//| manda su estado y la confirmacion de la orden anterior y recibe   |
//| a lo mas UNA orden con lotes ya calculados. El orden_id evita     |
//| colocar dos veces la misma orden si el servidor la reentrega.     |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
}

bool DealPropio(ulong ticket)
{
   return ticket != 0 && HistoryDealGetInteger(ticket, DEAL_MAGIC) == InpMagicNumber
          && HistoryDealGetInteger(ticket, DEAL_ENTRY) == DEAL_ENTRY_OUT;
}

double DealNeto(ulong ticket)
{
   return HistoryDealGetDouble(ticket, DEAL_PROFIT) + HistoryDealGetDouble(ticket, DEAL_SWAP) + HistoryDealGetDouble(ticket, DEAL_COMMISSION);
}

// Resultado realizado hoy (USD) de este EA
double PnlHoy()
{
   MqlDateTime d;
   TimeToStruct(TimeCurrent(), d);
   d.hour = 0; d.min = 0; d.sec = 0;
   if(!HistorySelect(StructToTime(d), TimeCurrent() + 60)) return 0;
   double total = 0;
   for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
   {
      ulong t = HistoryDealGetTicket(i);
      if(DealPropio(t)) total += DealNeto(t);
   }
   return total;
}

// Perdidas seguidas (cierres de este EA, ultimos 30 dias); un cierre en cero o ganador corta la racha
int RachaPerdidas()
{
   if(!HistorySelect(TimeCurrent() - 30 * 86400, TimeCurrent() + 60)) return 0;
   int racha = 0;
   for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
   {
      ulong t = HistoryDealGetTicket(i);
      if(!DealPropio(t)) continue;
      if(DealNeto(t) < 0) racha++;
      else break;
   }
   return racha;
}

// Riesgo de lo abierto, en % del balance (con SL: perdida hasta el SL; Swing sin SL: el % provisional de swing)
double RiesgoAbiertoPct()
{
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(bal <= 0) return 0;
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE), tv = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double pct = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpMagicNumber) continue;
      double sl = PositionGetDouble(POSITION_SL);
      if(sl > 0 && ts > 0)
         pct += PositionGetDouble(POSITION_VOLUME) * MathAbs(PositionGetDouble(POSITION_PRICE_OPEN) - sl) / ts * tv / bal * 100.0;
      else
         pct += InpRiskPercentSwing;
   }
   return pct;
}

void MasterAviso(const string texto)
{
   if(TimeCurrent() - g_master_aviso < 60) return;
   g_master_aviso = TimeCurrent();
   Print(texto);
}

void MasterAck(const string orden_id, const string estado, const string motivo)
{
   g_master_ack = StringFormat("{\"orden_id\":\"%s\",\"estado\":\"%s\",\"ticket\":%I64d,\"motivo\":\"%s\"}",
                               orden_id, estado, g_ultimo_ticket, motivo);
}

void MasterAckCierre(const string cierre_id, const string estado, const string posiciones_json)
{
   g_master_ack = StringFormat("{\"cierre_id\":\"%s\",\"estado\":\"%s\",\"posiciones\":[%s]}", cierre_id, estado, posiciones_json);
}

// El Master pide salir: cierra a mercado las posiciones de ESTE EA y cancela sus ordenes pendientes.
// Salir nunca se bloquea. true = no quedo nada abierto de este EA.
// posiciones_json (salida): un objeto {"ticket":...,"precio_cierre":...,"profit_usd":...} por cada posicion cerrada, separados por coma ("" si no cerro ninguna).
bool CerrarTodoMaster(const string motivo, string &posiciones_json)
{
   Print("MASTER: cierre ordenado -- ", motivo);
   posiciones_json = "";
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpMagicNumber
         || PositionGetString(POSITION_SYMBOL) != _Symbol) continue; // + simbolo: ver nota en InpEstrategia
      bool larga = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      // profit neto de la posicion todavia abierta: mismo criterio que DealNeto() para deals ya cerrados
      double profit_usd = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP) + PositionGetDouble(POSITION_COMMISSION);
      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};
      request.action    = TRADE_ACTION_DEAL;
      request.position  = ticket;
      request.symbol    = PositionGetString(POSITION_SYMBOL);
      request.volume    = PositionGetDouble(POSITION_VOLUME);
      request.type      = larga ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
      request.price     = larga ? SymbolInfoDouble(request.symbol, SYMBOL_BID) : SymbolInfoDouble(request.symbol, SYMBOL_ASK);
      request.deviation = 50;
      request.magic     = InpMagicNumber;
      request.comment   = "MTB-master-cierre";
      request.type_filling = FillingDelSimbolo(request.symbol);
      if(OrderSend(request, result))
      {
         Print("MASTER: posicion ", ticket, " cerrada");
         if(StringLen(posiciones_json) > 0) posiciones_json += ",";
         posiciones_json += StringFormat("{\"ticket\":%I64d,\"precio_cierre\":%.5f,\"profit_usd\":%.2f}", ticket, request.price, profit_usd);
      }
      else
         Print("MASTER: ERROR cerrando ", ticket, ": ", GetLastError(), " retcode ", result.retcode);
   }
   CancelarOrdenesPendientes(false);
   return CountPositions() == 0 && CountOrdenesPendientes() == 0;
}

void OnTimer()
{
   if(!InpModoMaster) return;
   CancelarOrdenesVencidas();
   MasterPulso();
}

void MasterPulso()
{
   string estado = StringFormat(
      "{\"balance\":%.2f,\"equity\":%.2f,\"pnl_hoy\":%.2f,\"racha\":%d,\"riesgo_abierto_pct\":%.4f,\"posiciones\":%d,\"pendientes\":%d,\"riesgo_pct\":%.4f,"
      + "\"tick_size\":%.10f,\"tick_value\":%.10f,\"vol_min\":%.4f,\"vol_max\":%.4f,\"vol_step\":%.4f,\"version\":\"1.27\"}",
      CapitalEfectivo(), AccountInfoDouble(ACCOUNT_EQUITY), PnlHoy(), RachaPerdidas(), RiesgoAbiertoPct(), CountPositions(), CountOrdenesPendientes(),
      EsSwingSM() ? InpRiskPercentSwing : InpRiskPercent,
      SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE), SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE),
      SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX), SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP));
   string acks = (StringLen(g_master_ack) > 0) ? "[" + g_master_ack + "]" : "[]";
   string payload = StringFormat("{\"account\":%I64d,\"mode\":\"%s\",\"robot\":\"%s\",\"simbolo\":\"%s\",\"temporalidad\":\"%s\",\"estado\":%s,\"acks\":%s}",
                                 AccountInfoInteger(ACCOUNT_LOGIN), ModoCuenta(), MTB_ROBOT_ID, InpSimboloConsulta, InpTemporalidad, estado, acks);

   char   datos[];
   char   respuesta[];
   string headers_respuesta;
   string headers = "Content-Type: application/json\r\nAuthorization: Bearer " + MTB_LICENSE_TOKEN + "\r\n";
   StringToCharArray(payload, datos, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", InpMasterUrl, headers, 10000, datos, respuesta, headers_respuesta);
   if(status == 404 || status == 429 || status >= 500)
   {
      // v1.26: fallo pasajero del servidor o del proxy -> un reintento a los 3 s (el pulso es idempotente: los acks se reenvian)
      Sleep(3000);
      ArrayFree(respuesta);
      ResetLastError();
      status = WebRequest("POST", InpMasterUrl, headers, 10000, datos, respuesta, headers_respuesta);
   }
   string cuerpo = CharArrayToString(respuesta);
   if(status == -1)
   {
      MasterAviso("MASTER: WebRequest fallo (err " + IntegerToString(GetLastError()) + "). Agrega https://mextradebot.com.mx en Herramientas > Opciones > Expert Advisors.");
      return;
   }
   if(status == 401 || status == 403)
   {
      EntrarStandby(cuerpo);
      return;
   }
   if(status != 200)
   {
      string resto = cuerpo;
      StringReplace(resto, "\r", " ");
      StringReplace(resto, "\n", " ");
      MasterAviso("MASTER: el servidor respondio HTTP " + IntegerToString(status) + " (" + StringSubstr(resto, 0, 120) + ") -- se reintenta en el siguiente pulso");
      return;
   }
   SalirStandby();
   g_master_ack = ""; // el servidor ya recibio la confirmacion

   int pc = StringFind(cuerpo, "\"cierre\":{");
   if(pc >= 0)
   {
      string cierre_id, motivo_cierre = "";
      if(ExtraerCampoStringDesde(cuerpo, "cierre_id", pc, cierre_id) && cierre_id != g_master_cierre_id)
      {
         ExtraerCampoStringDesde(cuerpo, "motivo", pc, motivo_cierre);
         g_master_cierre_id = cierre_id;
         string posiciones_json;
         bool cierre_ok = CerrarTodoMaster(motivo_cierre, posiciones_json);
         MasterAckCierre(cierre_id, cierre_ok ? "ejecutado" : "fallido", posiciones_json);
      }
      return; // un cierre tiene prioridad sobre cualquier orden
   }

   int pos = StringFind(cuerpo, "\"orden\":{");
   if(pos < 0) return; // sin orden
   string orden_id, direccion, estrategia = "";
   double entrada, stop, tp = 0, lotes, ajuste = 0;
   if(!ExtraerCampoStringDesde(cuerpo, "orden_id", pos, orden_id) || !ExtraerCampoStringDesde(cuerpo, "direccion", pos, direccion)
      || !ExtraerCampoNumeroDesde(cuerpo, "entrada", pos, entrada) || !ExtraerCampoNumeroDesde(cuerpo, "stop", pos, stop)
      || !ExtraerCampoNumeroDesde(cuerpo, "lotes", pos, lotes) || lotes <= 0)
   {
      MasterAviso("MASTER: orden con formato invalido: " + cuerpo);
      return;
   }
   ExtraerCampoNumeroDesde(cuerpo, "tp", pos, tp); // opcional
   ExtraerCampoStringDesde(cuerpo, "estrategia", pos, estrategia); // opcional -- "" si el servidor no lo manda (version vieja)
   bool es_swing_express = (estrategia == "swing_express");
   bool es_vela_medianoche = (estrategia == "vela_medianoche");
   string modo_entrada = "";
   ExtraerCampoStringDesde(cuerpo, "modo_entrada", pos, modo_entrada); // opcional -- "" con un servidor viejo => limite
   bool es_mercado = (modo_entrada == "mercado") && !es_swing_express && !es_vela_medianoche;
   if(orden_id == g_master_orden_id) return;       // reentrega de una orden que ya procese
   g_master_orden_id = orden_id;

   if(CountPositions() > 0 || CountOrdenesPendientes() > 0)
   {
      MasterAck(orden_id, "rechazada", "ya hay una operacion de este robot");
      return;
   }
   if(!CalcularAjuste(cuerpo, entrada, ajuste))
   {
      MasterAck(orden_id, "rechazada", "ajuste de precio no disponible");
      return;
   }
   double entrada_motor = entrada;
   entrada += ajuste;
   stop    += ajuste;
   if(tp > 0) tp += ajuste;
   g_ultimo_ticket = 0;

   if(es_swing_express)
   {
      // Swing Express manda entrada==stop a proposito (sin SL real, spec Sec. 4.4): no tiene geometria que validar
      // ni TP que calcular -- entra a mercado, ahora, y sale solo por el cierre que ordena el Master.
      ENUM_ORDER_TYPE tipo_mercado = (direccion == "long") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      if(ColocarOrdenMercado(tipo_mercado, lotes))
      {
         g_ultima_entrada_operada = entrada_motor;
         Print("MASTER: orden ", orden_id, " colocada (swing express, mercado) -- ", direccion, " ", _Symbol, " ", lotes, " lotes");
         MasterAck(orden_id, "colocada", "");
      }
      else
         MasterAck(orden_id, "rechazada", "el broker rechazo la orden");
      return;
   }

   double riesgo = MathAbs(entrada - stop);
   if(riesgo <= 0)
   {
      MasterAck(orden_id, "rechazada", "geometria invalida");
      return;
   }
   if(es_mercado)
   {
      // v1.27: entrada a mercado con el stop y TP del setup; lotes ajustados al riesgo planeado
      bool largo = (direccion == "long");
      double px = SymbolInfoDouble(_Symbol, largo ? SYMBOL_ASK : SYMBOL_BID);
      double riesgo_real = MathAbs(px - stop);
      if(px <= 0 || (largo ? (stop >= px) : (stop <= px)) || (tp > 0 && (largo ? (tp <= px) : (tp >= px))))
      {
         MasterAck(orden_id, "rechazada", "el precio ya paso el stop o el TP del setup");
         return;
      }
      double paso = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
      double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double lotes_m = MathMin(lotes, lotes * riesgo / riesgo_real);
      if(paso > 0) lotes_m = MathFloor(lotes_m / paso + 1e-9) * paso;
      if(lotes_m < vmin)
      {
         MasterAck(orden_id, "rechazada", "el precio esta demasiado lejos de la entrada: con el stop del setup el lote seria menor al minimo");
         return;
      }
      double tp_m = (tp > 0) ? tp : (largo ? px + InpTakeProfitR * riesgo_real : px - InpTakeProfitR * riesgo_real);
      double sl_m = SinStop() ? 0.0 : stop;
      if(ColocarOrdenMercadoConStop(largo ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, lotes_m, sl_m, tp_m))
      {
         g_ultima_entrada_operada = entrada_motor;
         Print("MASTER: orden ", orden_id, " colocada (mercado) -- ", direccion, " ", _Symbol, " ", lotes_m, " lotes (servidor ", lotes, ")");
         MasterAck(orden_id, "colocada", "");
      }
      else
         MasterAck(orden_id, "rechazada", "el broker rechazo la orden");
      return;
   }
   bool tp_ok = (tp > 0) && ((direccion == "long") ? (tp > entrada) : (tp < entrada));
   // Vela de Medianoche: sin TP (la salida es el cierre a las 7h que ordena el Master, o el stop de emergencia)
   double tp_final = es_vela_medianoche ? 0.0
                   : (tp_ok ? tp : ((direccion == "long") ? entrada + InpTakeProfitR * riesgo : entrada - InpTakeProfitR * riesgo));
   ENUM_ORDER_TYPE tipo = es_vela_medianoche ? ORDER_TYPE_BUY_STOP : ((direccion == "long") ? ORDER_TYPE_BUY_LIMIT : ORDER_TYPE_SELL_LIMIT);
   double sl_orden = SinStop() ? 0.0 : stop; // sin SL en Swing (S)/(M) y con monto >= CAPITAL_SIN_STOP; vela_medianoche lleva su stop de emergencia solo por debajo de ese monto
   datetime vencimiento = es_vela_medianoche ? VencimientoVelaMedianoche() : 0;

   if(ColocarOrdenPendiente(tipo, entrada, sl_orden, tp_final, lotes, vencimiento))
   {
      g_ultima_entrada_operada = entrada_motor;
      Print("MASTER: orden ", orden_id, " colocada -- ", direccion, " ", _Symbol, " ", lotes, " lotes");
      MasterAck(orden_id, "colocada", "");
   }
   else
      MasterAck(orden_id, "rechazada", "el broker rechazo la orden");
}

//+------------------------------------------------------------------+
//| CONSULTA AL MOTOR PROPIO (/api/setups)                            |
//+------------------------------------------------------------------+
bool ConsultarUltimoSetup(string &direccion, double &entrada, double &stop, double &tp, double &ajuste)
{
   string url = InpApiUrl + "?simbolo=" + InpSimboloConsulta + "&temporalidad=" + CodificarParametroUrl(InpTemporalidad)
              + "&cuenta=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "&modo=" + ModoCuenta() + "&robot=" + MTB_ROBOT_ID;
   if(InpDiasHistorico > 0)
      url += "&dias=" + IntegerToString(InpDiasHistorico);
   string headers = "Authorization: Bearer " + MTB_LICENSE_TOKEN + "\r\n";
   char   datos[];
   char   respuesta[];
   string headers_respuesta;

   ResetLastError();
   // 15s, no 5s: /api/setups es una funcion serverless (Vercel) que importa pandas/numpy --
   // un "cold start" tras ~5-15min sin trafico (normal para un EA que solo llama 1 vez por
   // vela H1) puede tardar mas de 5s en responder. Confirmado en vivo 13 sep 2026: la MISMA
   // URL fallaba (WebRequest devolvia un status invalido, ~1003) en la primera llamada tras
   // inactividad y funcionaba normal (200) al reintentar de inmediato -- clasico cold start,
   // no un bug de la API ni de este EA.
   int status = WebRequest("GET", url, headers, 15000, datos, respuesta, headers_respuesta);

   if(status == -1)
   {
      int err = GetLastError();
      if(err == 4060)
         Print("ERROR WebRequest: URL no permitida. Agrega ", InpApiUrl, " en Herramientas > Opciones > Expert Advisors.");
      else
      {
         Print("ERROR WebRequest: codigo ", err, " -- reintento en 60s");
         g_reintento_en = TimeCurrent() + 60;
      }
      return false;
   }
   if(status == 401 || status == 403)
   {
      EntrarStandby(CharArrayToString(respuesta));
      return false;
   }
   if(status >= 500)
   {
      // sin el cuerpo: la pagina de error de Cloudflare es HTML y llena el log
      Print("API respondio HTTP ", status, " -- reintento en 60s");
      g_reintento_en = TimeCurrent() + 60;
      return false;
   }
   if(status != 200)
   {
      Print("API respondio HTTP ", status, ": ", CharArrayToString(respuesta));
      return false;
   }
   SalirStandby();

   string cuerpo = CharArrayToString(respuesta);
   if(!ExtraerUltimoSetupConfirmado(cuerpo, direccion, entrada, stop, tp)) return false;
   return CalcularAjuste(cuerpo, entrada, ajuste);
}

//+------------------------------------------------------------------+
//| Diferencia broker - motor en la MISMA vela 15m (ref_ts UTC). Sin  |
//| referencia -> ajuste 0 (API vieja). Falla cerrado si la           |
//| diferencia es absurda: casi seguro el grafico es otro simbolo.    |
//+------------------------------------------------------------------+
bool CalcularAjuste(const string &json, double entrada, double &ajuste)
{
   ajuste = 0;
   double ref_ts, ref_cierre;
   if(!ExtraerCampoNumeroDesde(json, "ref_ts", 0, ref_ts) || !ExtraerCampoNumeroDesde(json, "ref_cierre", 0, ref_cierre) || ref_cierre <= 0)
   {
      Print("Aviso: la API no mando precio de referencia -- se opera sin ajuste de precio");
      return true;
   }
   // hora del servidor del broker = UTC + su desfase (redondeado a 15 min)
   long desfase = (long)MathRound((double)(TimeTradeServer() - TimeGMT()) / 900.0) * 900;
   datetime t_broker = (datetime)((long)ref_ts + desfase);
   int barra = iBarShift(_Symbol, PERIOD_M15, t_broker, false);
   double cierre_broker = (barra >= 0) ? iClose(_Symbol, PERIOD_M15, barra) : 0;
   if(cierre_broker <= 0)
   {
      Print("No se pudo leer la vela 15m del broker para el ajuste de precio -- no se opera este setup");
      return false;
   }
   ajuste = cierre_broker - ref_cierre;
   double pct = MathAbs(ajuste) / ref_cierre * 100.0;
   if(pct > InpAjusteMaxPct)
   {
      Print("BLOQUEO: el precio del grafico (", _Symbol, " ", cierre_broker, ") difiere ", DoubleToString(pct, 2),
            "% del motor (", InpSimboloConsulta, " ", ref_cierre, "). Revisa que el grafico sea el simbolo correcto.");
      return false;
   }
   Print("Ajuste de precio ", _Symbol, ": ", DoubleToString(ajuste, _Digits), " (", DoubleToString(pct, 3), "%) -- motor ",
         ref_cierre, " vs broker ", cierre_broker, " en la vela ", TimeToString(t_broker));
   return true;
}

//+------------------------------------------------------------------+
//| VELA DE MEDIANOCHE -- hora de Barcelona y vencimiento a las 9h    |
//| Portado 1:1 de MexTradeBot_OroMedianoche.mq5 (lineas 42-58); ese   |
//| archivo no se toca ni se referencia desde aqui, solo se copia la  |
//| logica de cambio de horario UE.                                   |
//+------------------------------------------------------------------+
datetime UltimoDomingo(int anio, int mes)
{
   MqlDateTime d;
   d.year = anio; d.mon = mes; d.day = 31; d.hour = 1; d.min = 0; d.sec = 0;
   datetime t = StructToTime(d);
   TimeToStruct(t, d);
   return t - (datetime)(d.day_of_week * 86400);
}

long OffsetBarcelona(datetime gmt)
{
   MqlDateTime d;
   TimeToStruct(gmt, d);
   bool verano = (gmt >= UltimoDomingo(d.year, 3) && gmt < UltimoDomingo(d.year, 10));
   return verano ? 7200 : 3600;
}

// Medianoche de HOY en Barcelona + 9h, convertida a hora de servidor (mismo patron de
// conversion que CalcularAjuste: GMT <-> servidor redondeado a 15 min).
datetime VencimientoVelaMedianoche()
{
   datetime ahora_gmt = TimeGMT();
   long     offset_bcn = OffsetBarcelona(ahora_gmt);
   datetime ahora_bcn = ahora_gmt + (datetime)offset_bcn; // "hora Barcelona" en campos UTC (truco de epoch desplazado)

   MqlDateTime m;
   TimeToStruct(ahora_bcn, m);
   m.hour = 0; m.min = 0; m.sec = 0;
   datetime medianoche_bcn   = StructToTime(m);           // medianoche de hoy en Barcelona (desplazada)
   datetime vencimiento_bcn  = medianoche_bcn + 9 * 3600;  // +9h, sigue desplazada
   datetime vencimiento_gmt  = vencimiento_bcn - (datetime)offset_bcn; // de vuelta a GMT real

   long desfase_servidor = (long)MathRound((double)(TimeTradeServer() - TimeGMT()) / 900.0) * 900;
   return vencimiento_gmt + (datetime)desfase_servidor;
}

//+------------------------------------------------------------------+
//| LICENCIA -- modo de cuenta, standby y autorizacion por orden      |
//+------------------------------------------------------------------+
string ModoCuenta()
{
   return (AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL) ? "real" : "demo";
}

void EntrarStandby(const string motivo)
{
   if(!g_standby)
      Print("STANDBY LOCK: operacion bloqueada por el Cerebro Master Trader -- ", motivo);
   g_standby = true;
   CancelarOrdenesPendientes(false); // una licencia rechazada no deja ordenes vivas
}

void SalirStandby()
{
   if(g_standby)
      Print("Licencia reautorizada por el Cerebro Master Trader -- se reanuda la operacion");
   g_standby = false;
}

//+------------------------------------------------------------------+
//| Pide autorizacion para UNA orden y los lotes calculados por el    |
//| servidor con la regla unica. Falla cerrado: cualquier respuesta   |
//| distinta de 200 con lotes > 0 cancela la orden.                   |
//+------------------------------------------------------------------+
bool AutorizarOrden(const string direccion, double entrada, double stop, double &lotes)
{
   lotes = 0;
   string payload = StringFormat(
      "{\"account\":%I64d,\"mode\":\"%s\",\"robot\":\"%s\",\"symbol\":\"%s\",\"type\":\"%s\","
      + "\"balance\":%.2f,\"riesgo_pct\":%.4f,\"entrada\":%.10f,\"stop\":%.10f,"
      + "\"tick_size\":%.10f,\"tick_value\":%.10f,\"vol_min\":%.4f,\"vol_max\":%.4f,\"vol_step\":%.4f}",
      AccountInfoInteger(ACCOUNT_LOGIN), ModoCuenta(), MTB_ROBOT_ID, _Symbol, direccion == "long" ? "buy" : "sell",
      CapitalEfectivo(), EsSwingSM() ? InpRiskPercentSwing : InpRiskPercent, entrada, stop,
      SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE), SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE),
      SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX),
      SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP));

   char   datos[];
   char   respuesta[];
   string headers_respuesta;
   string headers = "Content-Type: application/json\r\nAuthorization: Bearer " + MTB_LICENSE_TOKEN + "\r\n";
   StringToCharArray(payload, datos, 0, StringLen(payload)); // sin el \0 final: el servidor espera JSON limpio

   ResetLastError();
   int status = WebRequest("POST", InpAuthUrl, headers, 15000, datos, respuesta, headers_respuesta);
   string cuerpo = CharArrayToString(respuesta);

   if(status == 401 || status == 403)
   {
      EntrarStandby(cuerpo);
      return false;
   }
   if(status != 200)
   {
      Print("BLOQUEO DE SEGURIDAD: autorizacion no disponible (HTTP ", status, ", err ", GetLastError(), ") -- orden cancelada");
      return false;
   }
   if(!ExtraerCampoNumeroDesde(cuerpo, "lotes", 0, lotes) || lotes <= 0)
   {
      Print("Orden no colocada: ", cuerpo); // p.ej. capital insuficiente para el lote minimo sin exceder el riesgo
      lotes = 0;
      return false;
   }
   Print("Autenticacion Master Trader OK: ", direccion, " ", _Symbol, " -- ", lotes, " lotes");
   return true;
}

//+------------------------------------------------------------------+
//| Codifica los unicos caracteres especiales que aparecen en los     |
//| valores de InpTemporalidad ("Swing (H)", etc.) -- no es un        |
//| url-encode general, MQL5 no trae uno y no hace falta aqui.        |
//+------------------------------------------------------------------+
string CodificarParametroUrl(const string valor)
{
   string r = valor;
   StringReplace(r, " ", "%20");
   StringReplace(r, "(", "%28");
   StringReplace(r, ")", "%29");
   return r;
}

//+------------------------------------------------------------------+
//| PARSER MINIMO DE JSON -- a proposito, no una libreria completa    |
//| El formato de /api/setups con InpTemporalidad es fijo y conocido  |
//| (ver tradebotbuilder/api/setups.py): {..., "setups":[...],         |
//| "setups_confirmados":[{...,"direccion":"long","entrada":F,         |
//| "stop":F,"tp":F}, ...]} (setups_confirmados es la ULTIMA llave)  |
//| -- se busca el marcador de "setups_confirmados"   |
//| primero y SOLO se lee direccion/entrada/stop despues de ese punto, |
//| nunca del arreglo "setups" crudo -- si "setups_confirmados" viene  |
//| vacio ([]) no hay nada que leer despues del marcador y se regresa  |
//| false, que es lo correcto (no operar un setup sin confirmar).      |
//+------------------------------------------------------------------+
bool ExtraerCampoStringDesde(const string &json, const string campo, int desde, string &valor)
{
   string buscar = "\"" + campo + "\":\"";
   int pos = StringFind(json, buscar, desde);
   if(pos < 0) return false;
   pos += StringLen(buscar);
   int fin = StringFind(json, "\"", pos);
   if(fin < 0) return false;
   valor = StringSubstr(json, pos, fin - pos);
   return true;
}

bool ExtraerCampoNumeroDesde(const string &json, const string campo, int desde, double &valor)
{
   string buscar = "\"" + campo + "\":";
   int pos = StringFind(json, buscar, desde);
   if(pos < 0) return false;
   pos += StringLen(buscar);
   int fin = pos;
   int largo = StringLen(json);
   while(fin < largo)
   {
      ushort c = StringGetCharacter(json, fin);
      if((c >= '0' && c <= '9') || c == '.' || c == '-') fin++;
      else break;
   }
   if(fin == pos) return false;
   valor = StringToDouble(StringSubstr(json, pos, fin - pos));
   return true;
}

bool ExtraerUltimoSetupConfirmado(const string &json, string &direccion, double &entrada, double &stop, double &tp)
{
   int marcador = StringFind(json, "\"setups_confirmados\":[");
   if(marcador < 0) return false; // API vieja sin confirmacion -- no operar por seguridad

   int pos_ultimo = -1;
   int desde = marcador;
   while(true)
   {
      int p = StringFind(json, "\"direccion\":\"", desde);
      if(p < 0) break;
      pos_ultimo = p;
      desde = p + 1;
   }
   if(pos_ultimo < 0) return false; // setups_confirmados vacio -- nada que operar

   if(!ExtraerCampoStringDesde(json, "direccion", pos_ultimo, direccion)) return false;
   if(!ExtraerCampoNumeroDesde(json, "entrada", pos_ultimo, entrada)) return false;
   if(!ExtraerCampoNumeroDesde(json, "stop", pos_ultimo, stop)) return false;
   if(!ExtraerCampoNumeroDesde(json, "tp", pos_ultimo, tp)) tp = 0; // sin tp -> respaldo InpTakeProfitR en OnTick
   return true;
}

//+------------------------------------------------------------------+
//| ORDEN PENDIENTE (limite en el punto medio del FVG)                |
//+------------------------------------------------------------------+
// vencimiento: 0 (default) conserva el calculo de siempre (InpVelasExpiracion velas de InpTF);
// > 0 lo fija el llamador -- vela_medianoche manda aqui las 9h desde medianoche Barcelona.
bool ColocarOrdenPendiente(ENUM_ORDER_TYPE tipo, double precio, double sl, double tp, double lots, datetime vencimiento = 0)
{
   MqlTradeRequest request = {};
   MqlTradeResult  result  = {};

   request.action       = TRADE_ACTION_PENDING;
   request.symbol        = _Symbol;
   request.volume        = lots;
   request.type          = tipo;
   request.price         = NormalizeDouble(precio, _Digits);
   request.sl             = NormalizeDouble(sl, _Digits);
   request.tp             = NormalizeDouble(tp, _Digits);
   request.magic          = InpMagicNumber;
   request.comment        = InpComment;
   request.type_time      = ORDER_TIME_SPECIFIED;
   request.expiration     = (vencimiento > 0) ? vencimiento : TimeCurrent() + InpVelasExpiracion * PeriodSeconds(InpTF);

   if(!OrderSend(request, result))
   {
      Print("ERROR al colocar orden pendiente: ", GetLastError());
      return false;
   }
   g_ultimo_ticket = (long)result.order;
   Print("Orden pendiente colocada: ", EnumToString(tipo), " | Precio: ", precio, " | SL: ", sl, " | TP: ", tp, " | Lotes: ", lots);
   return true;
}

//+------------------------------------------------------------------+
//| ORDEN A MERCADO, SIN SL/TP (Swing Express)                         |
//| Swing Express no tiene stop ni take profit por diseno (spec       |
//| 2026-11-06 Sec. 4.4): entra ya al precio actual; su unica salida   |
//| es el cierre que ordena el Master (cambio de tendencia) o el       |
//| freno -InpPerdidaMaxPct%, igual que cualquier otra posicion.        |
//+------------------------------------------------------------------+
bool ColocarOrdenMercado(ENUM_ORDER_TYPE tipo, double lots)
{
   MqlTradeRequest request = {};
   MqlTradeResult  result  = {};

   request.action        = TRADE_ACTION_DEAL;
   request.symbol        = _Symbol;
   request.volume        = lots;
   request.type          = tipo;
   request.price         = (tipo == ORDER_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   request.sl             = 0.0;
   request.tp             = 0.0;
   request.deviation      = 50;
   request.magic          = InpMagicNumber;
   request.comment        = InpComment + "-SE";   // v1.25: marca de Swing Express (conserva el cierre forzado en Swing)
   request.type_filling   = FillingDelSimbolo(_Symbol);

   if(!OrderSend(request, result))
   {
      Print("ERROR al colocar orden a mercado (Swing Express): ", GetLastError());
      return false;
   }
   g_ultimo_ticket = (long)result.order;
   Print("Orden a mercado colocada (Swing Express): ", EnumToString(tipo), " | Precio: ", request.price, " | Lotes: ", lots);
   return true;
}

//+------------------------------------------------------------------+
//| ORDEN A MERCADO CON SL/TP (v1.27, Diario)                          |
//+------------------------------------------------------------------+
bool ColocarOrdenMercadoConStop(ENUM_ORDER_TYPE tipo, double lots, double sl, double tp)
{
   MqlTradeRequest request = {};
   MqlTradeResult  result  = {};

   request.action        = TRADE_ACTION_DEAL;
   request.symbol        = _Symbol;
   request.volume        = lots;
   request.type          = tipo;
   request.price         = (tipo == ORDER_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   request.sl            = NormalizeDouble(sl, _Digits);
   request.tp            = NormalizeDouble(tp, _Digits);
   request.deviation     = 50;
   request.magic         = InpMagicNumber;
   request.comment       = InpComment;
   request.type_filling  = FillingDelSimbolo(_Symbol);

   if(!OrderSend(request, result))
   {
      Print("ERROR al colocar orden a mercado: ", GetLastError());
      return false;
   }
   g_ultimo_ticket = (long)result.order;
   Print("Orden a mercado colocada: ", EnumToString(tipo), " | Precio: ", request.price, " | SL: ", sl, " | TP: ", tp, " | Lotes: ", lots);
   return true;
}

//+------------------------------------------------------------------+
//| CANCELAR ORDENES PENDIENTES YA VENCIDAS DE ESTE EA                |
//| (por si el broker no expira automaticamente la orden)             |
//+------------------------------------------------------------------+
void CancelarOrdenesVencidas()
{
   CancelarOrdenesPendientes(true);
}

//+------------------------------------------------------------------+
//| CANCELAR ORDENES PENDIENTES CUYO TP YA SE TOCO SIN LLENAR         |
//| Long: Bid >= TP; short: Ask <= TP (misma regla que el backtest).  |
//+------------------------------------------------------------------+
void CancelarOrdenesPorTP()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(!OrderSelect(ticket)) continue;
      if(OrderGetInteger(ORDER_MAGIC) != InpMagicNumber) continue;
      if(OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      double tp_orden = OrderGetDouble(ORDER_TP);
      if(tp_orden <= 0) continue;
      ENUM_ORDER_TYPE tipo = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      bool toco_tp = (tipo == ORDER_TYPE_BUY_LIMIT  && SymbolInfoDouble(_Symbol, SYMBOL_BID) >= tp_orden)
                  || (tipo == ORDER_TYPE_SELL_LIMIT && SymbolInfoDouble(_Symbol, SYMBOL_ASK) <= tp_orden);
      if(!toco_tp) continue;
      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};
      request.action = TRADE_ACTION_REMOVE;
      request.order   = ticket;
      if(OrderSend(request, result))
         Print("Orden pendiente #", ticket, " cancelada: el precio llego al TP (", tp_orden, ") antes de la entrada");
      else
         Print("ERROR al cancelar orden pendiente #", ticket, " por TP: ", GetLastError(), " (retcode ", result.retcode, ")");
   }
}

void CancelarOrdenesPendientes(bool solo_vencidas)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(!OrderSelect(ticket)) continue;
      if(OrderGetInteger(ORDER_MAGIC) != InpMagicNumber || OrderGetString(ORDER_SYMBOL) != _Symbol) continue; // + simbolo: ver nota en InpEstrategia
      datetime expiracion = (datetime)OrderGetInteger(ORDER_TIME_EXPIRATION);
      if(!solo_vencidas || (expiracion > 0 && TimeCurrent() >= expiracion))
      {
         MqlTradeRequest request = {};
         MqlTradeResult  result  = {};
         request.action = TRADE_ACTION_REMOVE;
         request.order   = ticket;
         if(!OrderSend(request, result))
            Print("ERROR al cancelar orden pendiente #", ticket, ": ", GetLastError(), " (retcode ", result.retcode, ")");
      }
   }
}

//+------------------------------------------------------------------+
//| CONTEO DE POSICIONES / ORDENES DE ESTE EA                         |
//+------------------------------------------------------------------+
//+------------------------------------------------------------------+
//| Cierra a mercado las posiciones de este EA cuya perdida flotante  |
//| (profit + swap) llega a InpPerdidaMaxPct del capital.             |
//+------------------------------------------------------------------+
void CerrarPorPerdidaMaxima()
{
   if(CapitalEfectivo() >= CAPITAL_SIN_STOP) return; // v1.28: sin cierre forzado con monto >= CAPITAL_SIN_STOP (ni siquiera Swing Express)
   // ponytail: capital = balance actual; con una posicion por EA es el balance al abrir,
   // salvo que otro EA de la misma cuenta cierre operaciones en medio.
   double limite = -CapitalEfectivo() * InpPerdidaMaxPct / 100.0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpMagicNumber) continue;
      // v1.25: Swing (S)/(M) del motor SMC aguanta el drawdown (sin cierre forzado); Swing Express ("-SE") lo conserva
      if(EsSwingSM() && StringFind(PositionGetString(POSITION_COMMENT), "-SE") < 0) continue;
      double perdida = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      if(perdida > limite) continue;

      bool larga = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};
      request.action    = TRADE_ACTION_DEAL;
      request.position  = ticket;
      request.symbol    = PositionGetString(POSITION_SYMBOL);
      request.volume    = PositionGetDouble(POSITION_VOLUME);
      request.type      = larga ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
      request.price     = larga ? SymbolInfoDouble(request.symbol, SYMBOL_BID) : SymbolInfoDouble(request.symbol, SYMBOL_ASK);
      request.deviation = 50;
      request.magic     = InpMagicNumber;
      request.comment   = "MTB-perdida-max";
      request.type_filling = FillingDelSimbolo(request.symbol);
      if(OrderSend(request, result))
         Print("CIERRE FORZADO -", InpPerdidaMaxPct, "%: ticket ", ticket, " perdida ", perdida, " (limite ", limite, ")");
      else
         Print("ERROR cierre forzado ticket ", ticket, ": ", GetLastError(), " retcode ", result.retcode);
   }
}

//+------------------------------------------------------------------+
//| Breakeven escalonado: el SL sube (nunca baja) segun la ganancia   |
//| en R. En Swing S/M (sin SL) 1R = 3% del balance (cierre forzado). |
//+------------------------------------------------------------------+
void MoverBreakeven()
{
   if(SinStop()) return; // v1.22: Swing (S)/(M) NUNCA llevan SL; v1.28: tampoco ninguna estrategia con monto >= CAPITAL_SIN_STOP (breakeven/trailing moverian un SL que no existe)
   if(EsVelaMedianoche()) return; // Vela de Medianoche: sin breakeven ni trailing -- stop de emergencia fijo y cierre a las 7h
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpMagicNumber) continue;

      string simbolo = PositionGetString(POSITION_SYMBOL);
      bool   larga   = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double entrada = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl      = PositionGetDouble(POSITION_SL);
      double tp      = PositionGetDouble(POSITION_TP);

      // R = distancia del SL original; se guarda la primera vez que se ve la posicion.
      // Swing S/M (sin SL): R = distancia de precio que equivale al cierre forzado (-3% del balance).
      string clave = "MTB_R_" + IntegerToString((long)ticket);
      double r = GlobalVariableCheck(clave) ? GlobalVariableGet(clave) : 0.0;
      if(r <= 0)
      {
         if(sl > 0)
            r = MathAbs(entrada - sl);
         else
         {
            double por_unidad = SymbolInfoDouble(simbolo, SYMBOL_TRADE_TICK_VALUE) / SymbolInfoDouble(simbolo, SYMBOL_TRADE_TICK_SIZE);
            double volumen    = PositionGetDouble(POSITION_VOLUME);
            if(por_unidad <= 0 || volumen <= 0) continue;
            r = CapitalEfectivo() * InpPerdidaMaxPct / 100.0 / (volumen * por_unidad);
         }
         if(r <= 0) continue;
         GlobalVariableSet(clave, r);
      }

      double precio   = larga ? SymbolInfoDouble(simbolo, SYMBOL_BID) : SymbolInfoDouble(simbolo, SYMBOL_ASK);
      double ganancia = (larga ? precio - entrada : entrada - precio) / r;
      double escalon;                                    // en R, donde debe quedar el SL
      if(ganancia >= 2.0)      escalon = 1.0;
      else if(ganancia >= 1.5) escalon = 0.5;
      else if(ganancia >= 1.0) escalon = 0.0;           // ponytail: breakeven = entrada; XM standard no cobra comision aparte
      else continue;

      int    digitos = (int)SymbolInfoInteger(simbolo, SYMBOL_DIGITS);
      double punto   = SymbolInfoDouble(simbolo, SYMBOL_POINT);
      double minimo  = SymbolInfoInteger(simbolo, SYMBOL_TRADE_STOPS_LEVEL) * punto; // distancia minima del broker
      double nuevo   = NormalizeDouble(larga ? entrada + escalon * r : entrada - escalon * r, digitos);
      string motivo  = "escalon +" + DoubleToString(escalon, 1) + "R";

      // desde 2R manda la estructura si protege mas que el escalon
      if(ganancia >= 2.0)
      {
         double est = NormalizeDouble(SLEstructura(simbolo, larga), digitos);
         if(est > 0 && MathAbs(precio - est) >= minimo && (larga ? (est > nuevo && est < precio) : (est < nuevo && est > precio)))
         {
            nuevo  = est;
            motivo = "estructura";
         }
      }
      if(sl > 0 && (larga ? nuevo <= sl + punto : nuevo >= sl - punto)) continue; // solo sube

      // si no cabe por la distancia minima del broker, se reintenta en el siguiente tick
      if(MathAbs(precio - nuevo) < minimo) continue;

      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};
      request.action   = TRADE_ACTION_SLTP;
      request.position = ticket;
      request.symbol   = simbolo;
      request.sl       = nuevo;
      request.tp       = tp;
      request.magic    = InpMagicNumber;
      if(OrderSend(request, result))
         Print("SL ", DoubleToString(ganancia, 2), "R: ticket ", ticket, " SL -> ", nuevo, " (", motivo, ")");
      else
         Print("ERROR moviendo SL ticket ", ticket, ": ", GetLastError(), " retcode ", result.retcode);
   }
}

//+------------------------------------------------------------------+
//| Ultimo swing confirmado en InpTF (fractal: extremo mas bajo/alto  |
//| que 2 velas cerradas a cada lado), menos/mas el spread. 0 = nada. |
//+------------------------------------------------------------------+
double SLEstructura(const string simbolo, bool larga)
{
   const int k = 2; // ponytail: fractal de 2 velas; subir k si el trailing resulta demasiado nervioso
   double spread = SymbolInfoInteger(simbolo, SYMBOL_SPREAD) * SymbolInfoDouble(simbolo, SYMBOL_POINT);
   for(int i = k + 1; i < 200; i++)
   {
      double v = larga ? iLow(simbolo, InpTF, i) : iHigh(simbolo, InpTF, i);
      if(v <= 0) return 0;
      bool swing = true;
      for(int j = 1; j <= k && swing; j++)
      {
         double a = larga ? iLow(simbolo, InpTF, i - j) : iHigh(simbolo, InpTF, i - j);
         double b = larga ? iLow(simbolo, InpTF, i + j) : iHigh(simbolo, InpTF, i + j);
         swing = larga ? (v < a && v < b) : (v > a && v > b);
      }
      if(swing) return larga ? v - spread : v + spread;
   }
   return 0;
}

ENUM_ORDER_TYPE_FILLING FillingDelSimbolo(const string simbolo)
{
   long modos = SymbolInfoInteger(simbolo, SYMBOL_FILLING_MODE);
   if((modos & SYMBOL_FILLING_FOK) != 0) return ORDER_FILLING_FOK;
   if((modos & SYMBOL_FILLING_IOC) != 0) return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
}

int CountPositions()
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionSelectByTicket(ticket) && PositionGetInteger(POSITION_MAGIC) == InpMagicNumber
         && PositionGetString(POSITION_SYMBOL) == _Symbol) // + simbolo: ver nota en InpEstrategia
         count++;
   }
   return count;
}

int CountOrdenesPendientes()
{
   int count = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket > 0 && OrderSelect(ticket) && OrderGetInteger(ORDER_MAGIC) == InpMagicNumber
         && OrderGetString(ORDER_SYMBOL) == _Symbol) // + simbolo: ver nota en InpEstrategia
         count++;
   }
   return count;
}
//+------------------------------------------------------------------+

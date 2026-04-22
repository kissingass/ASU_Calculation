import streamlit as st
import psychrolib as psy
import matplotlib.pyplot as plt
from psychrochart import PsychroChart
import numpy as np
import io
import pandas as pd

# Set psychrolib to use SI units
psy.SetUnitSystem(psy.SI)
st.set_page_config(page_title="공조기(AHU) 설계 프로그램", layout="wide")

if "ahu_list" not in st.session_state:
    st.session_state.ahu_list = []

st.title("🌬️ 자동 공조기(AHU) 설계 및 열량 계산 프로그램")
st.markdown("동절기 및 하절기 외기/급기 조건을 입력하면 **필요한 구성품, 열량, 유틸리티 사용량**을 자동 계산하고 **습공기 선도**에 프로세스를 표기합니다.")

# Inputs
st.sidebar.header("설계 조건 입력")

flow_rate_cmm = st.sidebar.number_input("풍량 (CMM - m³/min)", min_value=10, max_value=5000, value=200, step=10)
flow_rate_cmh = flow_rate_cmm * 60.0
atm_pressure = 101325.0 # standard atmospheric pressure in Pa

st.sidebar.subheader("🌞 하절기 조건 (Summer)")
sum_oa_db = st.sidebar.number_input("하절기 외기 온도 (℃)", value=33.0, step=1.0)
sum_oa_rh = st.sidebar.number_input("하절기 외기 습도 (%)", value=65.0, step=1.0)
sum_sa_db = st.sidebar.number_input("하절기 급기 온도 (℃)", value=15.0, step=1.0)
sum_sa_rh = st.sidebar.number_input("하절기 급기 습도 (%)", value=90.0, step=1.0)

st.sidebar.subheader("❄️ 동절기 조건 (Winter)")
win_oa_db = st.sidebar.number_input("동절기 외기 온도 (℃)", value=-10.0, step=1.0)
win_oa_rh = st.sidebar.number_input("동절기 외기 습도 (%)", value=50.0, step=1.0)
win_sa_db = st.sidebar.number_input("동절기 급기 온도 (℃)", value=22.0, step=1.0)
win_sa_rh = st.sidebar.number_input("동절기 급기 습도 (%)", value=40.0, step=1.0)

st.sidebar.subheader("🔥 가열 방식 선택")
heater_type = st.sidebar.radio("가열기(Heater) 방식", ["Heating Coil (온수/스팀)", "Burner (가스 직화)"])
reheater_type = st.sidebar.radio("재열기(Re-heater) 방식", ["Heating Coil (온수/스팀)", "Burner (가스 직화)"])

# 가습방식은 단열냉각가습으로 고정
st.sidebar.subheader("💨 추가 정압(Pa) 요소 (선택)")
opt_plenum_damper = st.sidebar.checkbox("Plenum Damper (+20 Pa)")
opt_plenum_bag = st.sidebar.checkbox("Plenum Bag Filter (+200 Pa)")
opt_filter_ceiling = st.sidebar.checkbox("Filter Ceiling (+80 Pa)")
opt_duct_pa = st.sidebar.number_input("급기 덕트 정압 (Pa)", min_value=0, max_value=2000, value=80, step=10)

st.sidebar.subheader("⚙️ 유틸리티 조건 설정")
chw_temp_diff_option = st.sidebar.radio("냉수 공급/환수 온도", ["7℃ / 12℃ (ΔT 5℃)", "7℃ / 17℃ (ΔT 10℃)"])
lng_heating_value = st.sidebar.number_input("LNG 발열량 (kcal/Nm³)", min_value=5000, max_value=20000, value=10000, step=100)
chw_dt = 5.0 if "5℃" in chw_temp_diff_option else 10.0

# Calculate Psychrometric properties
def get_air_props(db, rh):
    w = psy.GetHumRatioFromRelHum(db, rh/100.0, atm_pressure)
    h = psy.GetMoistAirEnthalpy(db, w)
    v = psy.GetMoistAirVolume(db, w, atm_pressure)
    return w, h, v

sum_oa_w, sum_oa_h, sum_oa_v = get_air_props(sum_oa_db, sum_oa_rh)
sum_sa_w, sum_sa_h, sum_sa_v = get_air_props(sum_sa_db, sum_sa_rh)

win_oa_w, win_oa_h, win_oa_v = get_air_props(win_oa_db, win_oa_rh)
win_sa_w, win_sa_h, win_sa_v = get_air_props(win_sa_db, win_sa_rh)

# Mass flow rate [kg/s] based on standard air density (공기 비중량)
air_density = 1.2 # kg/m3
mass_flow = (flow_rate_cmh / 3600.0) * air_density

# 공조기 내경 및 기본 필터 수량 사전 계산
face_velocity = 2.5 # m/s
inner_area = (flow_rate_cmh / 3600.0) / face_velocity
num_filters = int(np.ceil(inner_area / (0.61 * 0.61))) # 610x610 필터 기준

# Component Logic
components = {"Prefilter": True, "Post-filter": True, "Fan": True, "Silencer": True, 
              "Heater": False, "Cooling": False, "Humidifier": False, "Re-heater": False}

# Summer Logic
# Check if Cooling is needed
q_cooling_kw = 0.0
q_reheat_kw = 0.0
m_condensate_kg_h = 0.0
sum_cc_db = sum_sa_db # coil leaving temp
sum_cc_w = sum_sa_w

if sum_oa_h > sum_sa_h or sum_oa_w > sum_sa_w:
    components["Cooling"] = True
    # For dehumidification, air needs to be cooled to the dew point of the supply air or below.
    # We cool to SA humidity ratio saturation point.
    try:
        sum_cc_db = psy.GetTDewPointFromHumRatio(sum_sa_db, sum_sa_w, atm_pressure)
        if sum_cc_db > sum_sa_db:
            sum_cc_db = sum_sa_db
    except:
        sum_cc_db = sum_sa_db
    
    # Assume cooling coil leaves at 95% RH if dehumidifying
    sum_cc_w = sum_sa_w
    sum_cc_h = psy.GetMoistAirEnthalpy(sum_cc_db, sum_cc_w)
    
    q_cooling_kw = mass_flow * (sum_oa_h - sum_cc_h) / 1000.0 # h in J/kg, so /1000 for kW
    m_condensate_kg_h = mass_flow * (sum_oa_w - sum_cc_w) * 3600.0 # kg/h of water
    
    # Reheat
    if sum_cc_db < sum_sa_db:
        components["Re-heater"] = True
        q_reheat_kw = mass_flow * (sum_sa_h - sum_cc_h) / 1000.0

# Winter Logic
q_heater_kw = 0.0
m_humidifier_kg_h = 0.0
win_ph_db = win_sa_db
win_ph_w = win_oa_w
win_ph_h = win_oa_h

# Check if heating or humidification is needed
if win_oa_w < win_sa_w:
    components["Humidifier"] = True
    m_humidifier_kg_h = mass_flow * (win_sa_w - win_oa_w) * 3600.0
    # 단열냉각가습 고정: 가열기는 등엔탈피 선을 따라 급기 상태에 도달할 수 있는 예열 온도까지 공기를 가열
    win_ph_h = win_sa_h
    win_ph_w = win_oa_w
    try:
        win_ph_db = psy.GetTDryBulbFromEnthalpyAndHumRatio(win_ph_h, win_ph_w)
    except:
        win_ph_db = win_sa_db
else:
    win_ph_db = win_sa_db
    win_ph_w = win_oa_w
    win_ph_h = psy.GetMoistAirEnthalpy(win_ph_db, win_ph_w)

if win_oa_db < win_ph_db or win_oa_h < win_ph_h:
    components["Heater"] = True
    # 가열 코일 부하: (예열 엔탈피 - 외기 엔탈피) * 질량유량
    q_heater_kw = mass_flow * (win_ph_h - win_oa_h) / 1000.0

tab1, tab2, tab3, tab4, tab5 = st.tabs(["📊 공조기 구성 및 열량", "💧 유틸리티 소모량", "📈 습공기 선도", "📐 공조기 구성 및 크기", "📁 다중 공조기 요약"])

with tab1:
    st.subheader("✅ 필요 구성품 (Auto-detected)")
    cols = st.columns(4)
    idx = 0
    for comp, is_needed in components.items():
        color = "green" if is_needed else "lightgray"
        icon = "✔️" if is_needed else "❌"
        cols[idx % 4].markdown(f"**{icon} {comp}**")
        idx += 1
        
    st.markdown("---")
    st.subheader("🔥 필요 열량 및 용량")
    col1, col2, col3 = st.columns(3)
    col1.metric("냉각 코일 부하 (Cooling Load)", f"{max(0, q_cooling_kw):.1f} kW")
    col2.metric("가열 코일 부하 (Heating Load)", f"{max(0, q_heater_kw):.1f} kW")
    col3.metric("재열 코일 부하 (Reheat Load)", f"{max(0, q_reheat_kw):.1f} kW")
    
    col4, col5, col6 = st.columns(3)
    col4.metric("가습량 (Humidification)", f"{max(0, m_humidifier_kg_h):.1f} kg/h")
    col5.metric("결로수량 (Condensate)", f"{max(0, m_condensate_kg_h):.1f} kg/h")
    
    st.markdown("---")
    st.subheader("⚙️ 부속품 수량 (필터 및 가습기)")
    col7, col8, col9, col10 = st.columns(4)
    col7.metric("기본 필터 수량 (610x610)", f"{num_filters} 개")
    
    nozzle_capacity = 10.0 # kg/h per nozzle (assumption)
    num_nozzles = int(np.ceil(max(0, m_humidifier_kg_h) / nozzle_capacity)) if components["Humidifier"] else 0
    pump_lpm = (max(0, m_humidifier_kg_h) * 2.0) / 60.0 if components["Humidifier"] else 0.0
    
    # Pump Motor Calculation
    pump_head_m = 25.0 # assume 25m total head for spray nozzles
    pump_eff = 0.60
    pump_shaft_kw = (pump_lpm * pump_head_m) / (6120 * pump_eff) if components["Humidifier"] else 0.0
    pump_req_kw = pump_shaft_kw * 1.15 # 15% safety factor
    
    std_motors = [0.4, 0.75, 1.5, 2.2, 3.7, 5.5, 7.5, 11, 15, 18.5, 22, 30, 37, 45, 55, 75, 90, 110, 132, 160, 200]
    pump_motor = std_motors[-1]
    if components["Humidifier"] and pump_req_kw > 0:
        for m in std_motors:
            if m >= pump_req_kw:
                pump_motor = m
                break
    else:
        pump_motor = 0.0
        
    col8.metric("가습 펌프 유량", f"{pump_lpm:.1f} LPM")
    col9.metric("가습 펌프 모터 (표준)", f"{pump_motor:.2f} kW")
    col10.metric("가습 노즐 (10kg/h 기준)", f"{num_nozzles} 개")
    
    
    st.markdown("---")
    st.subheader("💨 시스템 정압 및 송풍기 동력 계산")
    
    pa_drops = {
        "Prefilter": 150, "Post-filter": 200, "Cooling": 150, 
        "Heater": 100, "Humidifier": 50, "Re-heater": 100, "Silencer": 50, "Fan": 0
    }
    
    total_pa = 0
    pa_breakdown = []
    
    for comp, is_needed in components.items():
        if is_needed and comp in pa_drops and pa_drops[comp] > 0:
            total_pa += pa_drops[comp]
            pa_breakdown.append(f"{comp}({pa_drops[comp]}Pa)")
            
    if opt_plenum_damper:
        total_pa += 20
        pa_breakdown.append("Plenum Damper(20Pa)")
    if opt_plenum_bag:
        total_pa += 200
        pa_breakdown.append("Plenum Bag(200Pa)")
    if opt_filter_ceiling:
        total_pa += 80
        pa_breakdown.append("Filter Ceiling(80Pa)")
        
    if opt_duct_pa > 0:
        total_pa += opt_duct_pa
        pa_breakdown.append(f"급기 덕트({opt_duct_pa}Pa)")
    
    st.write(f"**총 적용 정압 합계:** {total_pa} Pa")
    st.caption("요소별 정압: " + " + ".join(pa_breakdown))
    
    fan_eff = 0.65
    safety_factor = 1.15
    exact_fan_kw_total = (flow_rate_cmh / 3600.0) * total_pa / (fan_eff * 1000)
    
    num_fans = 2 if flow_rate_cmh >= 150000 else 1
    exact_fan_kw_per_fan = exact_fan_kw_total / num_fans
    req_motor_kw_per_fan = exact_fan_kw_per_fan * safety_factor
    
    std_motors = [0.4, 0.75, 1.5, 2.2, 3.7, 5.5, 7.5, 11, 15, 18.5, 22, 30, 37, 45, 55, 75, 90, 110, 132, 160, 200]
    selected_motor = std_motors[-1]
    for m in std_motors:
        if m >= req_motor_kw_per_fan:
            selected_motor = m
            break
            
    col6.metric(f"선정 모터 ({'2세트' if num_fans == 2 else '1세트'})", f"{selected_motor} kW × {num_fans}")
    
    c7, c8, c9 = st.columns(3)
    c7.metric("총 정압 합계", f"{total_pa} Pa")
    c8.metric(f"이론 축동력{' (1대당)' if num_fans == 2 else ''}", f"{exact_fan_kw_per_fan:.1f} kW")
    c9.metric(f"설계 동력 (+15%){' (1대당)' if num_fans == 2 else ''}", f"{req_motor_kw_per_fan:.1f} kW")

    st.markdown("### 🧮 상세 계산 수식 및 과정")
    with st.expander("각 구성품 부하 계산식 및 산출 과정 보기", expanded=True):
        st.markdown(f"**1. 공기 질량 유량 (Mass Flow):** `풍량(CMM) / 60 × 비중량`  \n"
                    f"  > `{flow_rate_cmm} / 60 × {air_density}` = **{mass_flow:.2f} kg/s**")
        
        if components["Cooling"]:
            st.markdown(f"**2. 냉각 코일 부하:** `질량유량 × (하절기 외기 엔탈피 - 코일출구 엔탈피) / 1000`  \n"
                        f"  > `{mass_flow:.2f} × ({sum_oa_h/1000:.2f} - {sum_cc_h/1000:.2f})` = **{max(0, q_cooling_kw):.1f} kW**")
            
        if components["Heater"]:
            st.markdown(f"**3. 가열 코일 부하:** `질량유량 × (가열기 출구 엔탈피 - 동절기 외기 엔탈피) / 1000`  \n"
                        f"  > `{mass_flow:.2f} × ({win_ph_h/1000:.2f} - {win_oa_h/1000:.2f})` = **{max(0, q_heater_kw):.1f} kW**")
            
        if components["Re-heater"]:
            st.markdown(f"**4. 재열 코일 부하:** `질량유량 × (하절기 급기 엔탈피 - 코일출구 엔탈피) / 1000`  \n"
                        f"  > `{mass_flow:.2f} × ({sum_sa_h/1000:.2f} - {sum_cc_h/1000:.2f})` = **{max(0, q_reheat_kw):.1f} kW**")
            
        if components["Humidifier"]:
            st.markdown(f"**5. 가습량:** `질량유량 × (동절기 급기 절대습도 - 동절기 외기 절대습도) × 3600`  \n"
                        f"  > `{mass_flow:.2f} × ({win_sa_w:.5f} - {win_oa_w:.5f}) × 3600` = **{max(0, m_humidifier_kg_h):.1f} kg/h**")
            
        if m_condensate_kg_h > 0:
            st.markdown(f"**6. 결로수량:** `질량유량 × (하절기 외기 절대습도 - 코일출구 절대습도) × 3600`  \n"
                        f"  > `{mass_flow:.2f} × ({sum_oa_w:.5f} - {sum_cc_w:.5f}) × 3600` = **{max(0, m_condensate_kg_h):.1f} kg/h**")
            
        st.markdown(f"**7. 송풍기 총 동력 (Total):** `(풍량(CMM) / 60) × 정압 / (효율 × 1000)`  \n"
                    f"  > `({flow_rate_cmm} / 60) × {total_pa} / ({fan_eff} × 1000)` = **{exact_fan_kw_total:.1f} kW**")
                    
    df_tab1 = pd.DataFrame([
        {"항목": "풍량 (CMM)", "값": f"{flow_rate_cmm} CMM"},
        {"항목": "냉각 코일 부하", "값": f"{max(0, q_cooling_kw):.1f} kW"},
        {"항목": "가열 코일 부하", "값": f"{max(0, q_heater_kw):.1f} kW"},
        {"항목": "재열 코일 부하", "값": f"{max(0, q_reheat_kw):.1f} kW"},
        {"항목": "가습량", "값": f"{max(0, m_humidifier_kg_h):.1f} kg/h"},
        {"항목": "결로수량", "값": f"{max(0, m_condensate_kg_h):.1f} kg/h"},
        {"항목": "기본 필터 수량", "값": f"{num_filters} 개"},
        {"항목": "가습 펌프 모터", "값": f"{pump_motor:.2f} kW"},
        {"항목": "총 적용 정압", "값": f"{total_pa} Pa"},
        {"항목": "송풍기 설계 동력 (총합)", "값": f"{req_motor_kw_per_fan * num_fans:.1f} kW"},
        {"항목": "선정 모터", "값": f"{selected_motor} kW × {num_fans}세트"}
    ])
    buf1 = io.BytesIO()
    df_tab1.to_excel(buf1, index=False, engine='openpyxl')
    st.download_button(label="📥 공조기 구성 및 열량 엑셀 다운로드", data=buf1.getvalue(), file_name="AHU_Capacity_Report.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

with tab2:
    st.subheader("🚰 운영 유틸리티 소모량 계산")
    chw_title = "7/12℃" if chw_dt == 5.0 else "7/17℃"
    st.info(f"※ 냉수 온도차 {int(chw_dt)}℃, 온수 온도차 5℃, LNG 발열량 {lng_heating_value:,} kcal/Nm³ (효율 90%) 기준입니다.")
    
    # Water for cooling: Q = m * Cp * dT -> m = Q / (Cp * dT)
    chw_flow_kg_s = max(0, q_cooling_kw) / (4.18 * chw_dt)
    chw_flow_lpm = chw_flow_kg_s * 60.0
    
    st.write(f"- **냉수 (Chilled Water, {chw_title}):** 약 {chw_flow_lpm:.1f} LPM (Liter Per Minute)")
    st.markdown(f"  > `수식: 냉각 부하 {max(0, q_cooling_kw):.1f} kW / (물비열 4.18 × 온도차 {int(chw_dt)}) × 60`")
    
    # Heating Coil & Burner Calculation
    hw_q_kw = 0.0
    gas_q_kw = 0.0
    
    if components["Heater"]:
        if heater_type == "Heating Coil (온수/스팀)":
            hw_q_kw += max(0, q_heater_kw)
        else:
            gas_q_kw += max(0, q_heater_kw)
            
    if components["Re-heater"]:
        if reheater_type == "Heating Coil (온수/스팀)":
            hw_q_kw += max(0, q_reheat_kw)
        else:
            gas_q_kw += max(0, q_reheat_kw)
        
    hw_flow_kg_s = hw_q_kw / (4.18 * 5.0)
    hw_flow_lpm = hw_flow_kg_s * 60.0
    
    gas_flow_nm3_h = gas_q_kw * 860 / (lng_heating_value * 0.9)
    
    if hw_q_kw > 0:
        st.write(f"- **온수 (Hot Water, 온수코일 적용시):** 약 {hw_flow_lpm:.1f} LPM")
        st.markdown(f"  > `수식: 온수 가열부하 합계 {hw_q_kw:.1f} kW / (물비열 4.18 × 온도차 5) × 60`")
        
    if gas_q_kw > 0:
        st.write(f"- **가스 (LNG, 버너 적용시):** 약 {gas_flow_nm3_h:.1f} Nm³/h")
        st.markdown(f"  > `수식: 가스 가열부하 합계 {gas_q_kw:.1f} kW × 860 kcal/h / (발열량 {lng_heating_value:,} × 효율 0.9)`")
        
    st.write(f"- **가습용 스팀/순수 (Humidifier):** {max(0, m_humidifier_kg_h):.1f} kg/h")
    st.write(f"- **전력 (Fan Motor, 표준 모터 기준):** {selected_motor:.1f} kW × {num_fans}대 (실제 총 축동력: {exact_fan_kw_total:.1f} kW)")
    st.markdown(f"  > `수식: (풍량 {flow_rate_cmm} CMM / 60) × 총 정압 {total_pa} / (효율 0.65 × 1000) = {exact_fan_kw_total:.1f} kW`")
    st.write(f"- **제어용 에어 (Instrument Air):** 밸브 및 댐퍼 제어용 상시 소량 사용 (약 50~100 LPM)")
    
    df_tab2 = pd.DataFrame([
        {"항목": "냉수 (Chilled Water)", "값": f"{chw_flow_lpm:.1f} LPM"},
        {"항목": "온수 (Hot Water)", "값": f"{hw_flow_lpm:.1f} LPM" if hw_q_kw > 0 else "-"},
        {"항목": "가스 (LNG)", "값": f"{gas_flow_nm3_h:.1f} Nm³/h" if gas_q_kw > 0 else "-"},
        {"항목": "가습용 스팀/순수", "값": f"{max(0, m_humidifier_kg_h):.1f} kg/h" if components["Humidifier"] else "-"},
        {"항목": "전력 (모터 합계)", "값": f"{(selected_motor * num_fans) + pump_motor:.2f} kW"}
    ])
    buf2 = io.BytesIO()
    df_tab2.to_excel(buf2, index=False, engine='openpyxl')
    st.download_button(label="📥 유틸리티 소모량 엑셀 다운로드", data=buf2.getvalue(), file_name="AHU_Utility_Report.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

with tab3:
    st.subheader("📈 공기 변화 프로세스 (습공기 선도)")
    
    try:
        # Load default chart
        chart = PsychroChart.create()
        fig, ax = plt.subplots(figsize=(10, 8))
        chart.plot(ax=ax)
        
        # Plot points
        # Summer OA
        ax.plot(sum_oa_db, sum_oa_w * 1000, 'ro', markersize=8, label="Sum OA")
        # Summer SA
        ax.plot(sum_sa_db, sum_sa_w * 1000, 'bo', markersize=8, label="Sum SA")
        if components["Cooling"]:
            ax.plot(sum_cc_db, sum_cc_w * 1000, 'co', markersize=6, label="Cooling Coil Out")
            # Draw lines
            ax.plot([sum_oa_db, sum_cc_db], [sum_oa_w * 1000, sum_cc_w * 1000], 'b-', linewidth=2)
            if components["Re-heater"]:
                ax.plot([sum_cc_db, sum_sa_db], [sum_cc_w * 1000, sum_sa_w * 1000], 'r-', linewidth=2)
            else:
                ax.plot([sum_oa_db, sum_sa_db], [sum_oa_w * 1000, sum_sa_w * 1000], 'b-', linewidth=2)
                
        # Winter OA
        ax.plot(win_oa_db, win_oa_w * 1000, 'rs', markersize=8, label="Win OA")
        # Winter SA
        ax.plot(win_sa_db, win_sa_w * 1000, 'bs', markersize=8, label="Win SA")
        
        if components["Heater"]:
            ax.plot(win_ph_db, win_ph_w * 1000, 'yo', markersize=6, label="Heater Out")
            ax.plot([win_oa_db, win_ph_db], [win_oa_w * 1000, win_ph_w * 1000], 'r-', linewidth=2)
            if components["Humidifier"]:
                ax.plot([win_ph_db, win_sa_db], [win_ph_w * 1000, win_sa_w * 1000], 'g-', linewidth=2)
                
        ax.legend(loc='upper left')
        st.pyplot(fig)
        
        # Download button
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        buf.seek(0)
        st.download_button(
            label="💾 습공기 선도 이미지 다운로드 (PNG)",
            data=buf,
            file_name="psychrometric_chart.png",
            mime="image/png"
        )
        
    except Exception as e:
        st.error(f"습공기 선도를 그리는 중 오류가 발생했습니다: {e}")

with tab4:
    st.subheader("📐 공조기(AHU) 예상 외형 크기 및 구성품 배열")
    st.info("※ 풍량 및 통과 풍속(코일 단면속도 약 2.5 m/s)을 기준으로 추정한 개략적인 외형 치수입니다. (단위: m)")
    
    # Calculate Inner Area
    face_velocity = 2.5 # m/s
    inner_area = (flow_rate_cmh / 3600.0) / face_velocity
    
    # Assume Aspect Ratio W:H = 1.2 : 1
    w_in = np.sqrt(inner_area * 1.2)
    h_in = inner_area / w_in
    
    # Round to nearest 0.05m
    w_in = np.ceil(w_in * 20) / 20.0
    h_in = np.ceil(h_in * 20) / 20.0
    
    # Outer Dimensions: Add panel 50mmx2, base frame 150mm
    W_out = w_in + 0.1
    H_out = h_in + 0.1 + 0.15
    
    # Component Lengths
    comp_L = []
    total_L = 0.0
    
    inlet_L = 0.6
    if opt_plenum_damper: inlet_L += 0.5
    comp_L.append(("Inlet / Mixing Box", inlet_L))
    total_L += inlet_L
    
    # 2. Heater
    if components.get("Heater", False):
        L = 0.5 if heater_type.startswith("Heating Coil") else 1.5
        comp_L.append(("Heater", L))
        total_L += L
        
    # 3. Pre-filter (and Bag filter if exists)
    if components.get("Prefilter", False):
        comp_L.append(("Prefilter", 0.4))
        total_L += 0.4
    if components.get("Bag filter", False):
        comp_L.append(("Bag filter", 0.8))
        total_L += 0.8
        
    # 4. Cooling
    if components.get("Cooling", False):
        comp_L.append(("Cooling Coil", 0.6))
        total_L += 0.6
        
    # 5. Humidifier
    if components.get("Humidifier", False):
        L = 1.5 # Water Spray
        comp_L.append(("Humidifier\n(Water Spray)", L))
        total_L += L
        
    # 6. Re-heater
    if components.get("Re-heater", False):
        L = 0.5 if reheater_type.startswith("Heating Coil") else 1.5
        comp_L.append(("Re-heater", L))
        total_L += L
        
    # 7. Post-filter
    if components.get("Post-filter", False) or opt_plenum_bag:
        comp_L.append(("Post-filter", 0.8))
        total_L += 0.8
        
    # 8. Fan
    if components.get("Fan", False):
        fan_L = max(1.2, w_in * 1.2)
        fan_L = np.ceil(fan_L * 10) / 10.0
        fan_name = "Fan Section\n(2 Sets)" if flow_rate_cmh >= 150000 else "Fan Section"
        comp_L.append((fan_name, fan_L))
        total_L += fan_L
        
    # 9. Silencer
    if components.get("Silencer", False):
        comp_L.append(("Silencer", 1.0))
        total_L += 1.0
        
    total_L = np.ceil(total_L * 10) / 10.0
    
    # Metrics
    c10, c11, c12 = st.columns(3)
    c10.metric("전체 길이 (Length)", f"{total_L:.1f} m")
    c11.metric("외형 폭 (Width)", f"{W_out:.2f} m")
    c12.metric("외형 높이 (Height)", f"{H_out:.2f} m")
    
    st.markdown("---")
    st.markdown("### 🛠️ 공조기 배열도 (측면도)")
    
    import matplotlib.patches as patches
    fig_ahu, ax_ahu = plt.subplots(figsize=(max(10, total_L), 4))
    
    current_x = 0
    colors = {
        "Inlet / Mixing Box": "#e0e0e0",
        "Prefilter": "#b3e5fc",
        "Bag filter": "#81d4fa",
        "Cooling Coil": "#90caf9",
        "Heater": "#ffcc80",
        "Humidifier\n(Water Spray)": "#a5d6a7",
        "Re-heater": "#ffb74d",
        "Post-filter": "#4fc3f7",
        "Fan Section": "#ce93d8",
        "Fan Section\n(2 Sets)": "#ce93d8",
        "Silencer": "#bcaaa4"
    }
    
    for name, length in comp_L:
        if length <= 0: continue
        color = colors.get(name, "#eeeeee")
        rect = patches.Rectangle((current_x, 0), length, H_out, linewidth=2, edgecolor='black', facecolor=color, alpha=0.8)
        ax_ahu.add_patch(rect)
        
        # Add text inside rectangle
        ax_ahu.text(current_x + length/2, H_out/2, name.replace(" ", "\n"), 
                    ha='center', va='center', fontsize=10, fontweight='bold',
                    rotation=0 if length > 0.6 else 90)
        
        # Dimension line below
        ax_ahu.annotate(f"{length:.1f}m", xy=(current_x, -0.1*H_out), xytext=(current_x + length, -0.1*H_out),
                        arrowprops=dict(arrowstyle="<->", shrinkA=0, shrinkB=0), ha='center', va='center')
        ax_ahu.text(current_x + length/2, -0.15*H_out, f"{length:.1f}m", ha='center', va='top', fontsize=9)
        
        current_x += length
        
    ax_ahu.set_xlim(-0.1 * total_L, total_L * 1.1)
    ax_ahu.set_ylim(-0.4 * H_out, H_out * 1.2)
    ax_ahu.axis('off')
    
    # Total dimension
    ax_ahu.annotate("", xy=(0, H_out + 0.1*H_out), xytext=(total_L, H_out + 0.1*H_out),
                    arrowprops=dict(arrowstyle="<->", shrinkA=0, shrinkB=0))
    ax_ahu.text(total_L/2, H_out + 0.15*H_out, f"Total Length = {total_L:.1f} m", ha='center', va='bottom', fontweight='bold', fontsize=12)
    
    # Height dimension
    ax_ahu.annotate("", xy=(-0.05*total_L, 0), xytext=(-0.05*total_L, H_out),
                    arrowprops=dict(arrowstyle="<->", shrinkA=0, shrinkB=0))
    ax_ahu.text(-0.07*total_L, H_out/2, f"H = {H_out:.2f} m", ha='right', va='center', rotation=90, fontweight='bold', fontsize=12)
    
    st.pyplot(fig_ahu)

with tab5:
    st.subheader("📁 다중 공조기 계산 및 전체 요약")
    
    col_name, col_btn = st.columns([3, 1])
    ahu_name = col_name.text_input("현재 구성된 공조기 이름 (AHU Name)", value=f"AHU-{len(st.session_state.ahu_list)+1}")
    
    if col_btn.button("현재 공조기 리스트에 저장"):
        current_ahu = {
            "공조기 이름": ahu_name,
            "풍량 (CMM)": flow_rate_cmm,
            "냉각 코일 부하 (kW)": max(0, q_cooling_kw),
            "가열 코일 부하 (kW)": max(0, q_heater_kw),
            "재열 코일 부하 (kW)": max(0, q_reheat_kw),
            "가습량 (kg/h)": max(0, m_humidifier_kg_h),
            "결로수량 (kg/h)": max(0, m_condensate_kg_h),
            "냉수 소모량 (LPM)": chw_flow_lpm if q_cooling_kw > 0 else 0.0,
            "온수 소모량 (LPM)": hw_flow_lpm if hw_q_kw > 0 else 0.0,
            "가스 소모량 (Nm³/h)": gas_flow_nm3_h if gas_q_kw > 0 else 0.0,
            "전력 소모량 (kW)": (selected_motor * num_fans) + pump_motor,
            "송풍기 정압 (Pa)": total_pa
        }
        st.session_state.ahu_list.append(current_ahu)
        st.success(f"'{ahu_name}' 공조기가 리스트에 저장되었습니다!")
        st.rerun()
        
    if st.session_state.ahu_list:
        df_all = pd.DataFrame(st.session_state.ahu_list)
        
        # Calculate Totals
        numeric_cols = df_all.select_dtypes(include=[np.number]).columns.tolist()
        totals = df_all[numeric_cols].sum()
        totals["공조기 이름"] = "TOTAL (합계)"
        if "송풍기 정압 (Pa)" in totals:
            totals["송풍기 정압 (Pa)"] = "-" # Summing static pressure doesn't make sense
            
        # Append total row
        df_summary = pd.concat([df_all, pd.DataFrame([totals])], ignore_index=True)
        
        st.markdown("### 📋 저장된 공조기 리스트 및 합계")
        st.dataframe(df_summary.style.format(precision=1))
        
        # Download combined excel
        buf3 = io.BytesIO()
        df_summary.to_excel(buf3, index=False, engine='openpyxl')
        
        st.download_button(label="📥 전체 공조기 요약 엑셀 다운로드", data=buf3.getvalue(), file_name="Total_AHU_Summary.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_total")
        
        if st.button("초기화 (리스트 비우기)"):
            st.session_state.ahu_list = []
            st.rerun()

// SPDX-License-Identifier: GPL-3.0-or-later
// Compiled with -DSTUDIO_RELAY by beacon_state.cpp, with Arduino Crypto.
static bool hostIdle=true;
static unsigned resets;
static bool studioRelayIdle(){return hostIdle;}
static void studioRelayResetRX(){++resets;}
static unsigned retirements;
static void studioRelayRetireRX(){++retirements;}
static Vec relayCommand(int op,int cap=4,bool onward=false) {
    Vec r=control(1);
    r[1]='R';r[2]='L';r[4]=op;
    if (op==2||op==3) {
        r.resize(65);r[13]=FEND;r[29]=FESC;
        if(onward)r[45]=27;
        r[62]=60;r[64]=cap;
    }
    return r;
}
static void armRelay(int cap=4,bool onward=false){
    check(send(relayCommand(2,cap,onward))[14]==1,"prepare");
    const unsigned was=resets;
    check(send(relayCommand(3,cap,onward))[14]==3 && tx.active() && resets==was+1,"arm and purge");
}
static void relayCases(){
    uint8_t out[254]={};
    Vec p(243,0);
    p[0]=0x50;p[2]=FEND;p[18]=FESC;p[35]=42;
    auto status=[](){return send(relayCommand(1));};
    auto accept=[&](){return tx.relayReceive(p.data(),uint16_t(p.size()));};
    check(!accept() && !status()[14],"off at boot");
    auto cmd=relayCommand(2);
    cmd[12]=8;check(send(cmd).empty(),"serial mismatch");
    for(int i:{13,29,62,64}){
        cmd=relayCommand(2);cmd[i]=0;check(send(cmd)[13]==1,"invalid route");
    }
    check(send(relayCommand(2,121))[13]==1,"budget ceiling");
    hostIdle=false;check(send(relayCommand(2))[13]==2,"busy host");
    hostIdle=true;
    check(send(relayCommand(2))[14]==1,"prepare in standby");
    check(send(control(2))[13]==2,"sender excluded");
    check(send(relayCommand(3))[13]==3,"radio required");
    radio_online=true;
    check(send(relayCommand(3,2))[13]==4,"arm bound to budget");
    lora_bitrate=2499;check(send(relayCommand(3))[13]==6,"rate guard");
    lora_bitrate=5000;step(600001);
    check(send(relayCommand(3))[13]==4,"expired preparation");
    start();check(send(relayCommand(2))[13]==2,"relay excluded");
    send(relayCommand(4));check(tx.active(),"relay stop cannot interrupt sender");
    send(control(4));
    armRelay();send(relayCommand(4));send(relayCommand(4));
    check(!tx.active() && retirements==1,"stop retires one RX epoch");
    armRelay();step(60000);
    check(!tx.active() && retirements==2,"timer retires RX epoch");
    armRelay();clockMs+=60000;
    check(accept() && !tx.active() && retirements==3,"expiry during delivery consumes current RX");
    clockMs=UINT32_MAX-500;
    armRelay(2);
    Canvas screen;
    check(tx.overlay(screen,false,"5653") && screen.rows.empty(),"visibility probe never paints relay");
    check(tx.overlay(screen,true,"5653") &&
          screen.rows=="5653\nRNS RELAY\n01:00 left\nTX 0/2\nDrop 0\nBTN stops\n","relay ID and controls");
    bt_state=BT_STATE_PAIRING;
    screen.rows="unchanged";
    check(!tx.overlay(screen,true,"5653") && screen.rows=="unchanged","relay respects pairing priority");
    bt_state=0;
    check(send(control(4))[13]==2 && tx.active(),"sender stop cannot interrupt relay");
    for(int i:{0,2,18,34}){
        p[i]^=1;check(accept()&&!tx.pending(),"ignore unrelated envelope");p[i]^=1;
    }
    for(int n:{0,1,34,35,255,508}){
        Vec odd=p;odd.resize(n);
        check(tx.relayReceive(odd.data(),n) && !tx.pending(),"size bounds");
    }
    p[1]=7;accept();check(!tx.pending(),"hop ceiling");p[1]=0;
    check(accept() && status()[14]==7,"pending");
    p[1]=2;accept();p[1]=0;
    check(status()[20]==2,"duplicate with different hop");
    check(tx.take(out)==227 && !out[0] && out[1]==1 && !memcmp(out+2,p.data()+18,225),"final delivery");
    tx.completed(true);
    accept();check(status()[20]==3,"duplicate after send");
    p[36]++;accept();
    step(999);check(!tx.take(out),"minimum interval across wrap");
    step(1);check(tx.take(out)==227,"second peer");
    tx.completed(true);
    check(!tx.active() && !status()[14] && status()[18]==2 && !status()[23],"cap and wipe");
    check(retirements==4,"TX cap retires RX epoch");
    armRelay(4,true);
    p.resize(254);p[1]=6;accept();
    check(tx.take(out)==254 && out[0]==0x50 && out[1]==7 && out[2]==27 &&
        !memcmp(out+18,p.data()+18,236),"onward route");
    tx.completed(false);check(!tx.active() && status()[20]==1,"modem failure");
    armRelay(8);for(int i=0;i<5;i++){p[37]++;accept();}
    check(status()[20]==1,"queue bound");
    step(2500);check(!tx.take(out)&&status()[20]==5,"stale queue discard");
    p[37]++;accept();
    check(tx.consumeButton(10)&&!tx.active()&&!tx.take(out),"button stop");
    armRelay();accept();clockMs+=60000;
    check(!tx.take(out)&&!tx.active(),"expiry at TX");
    armRelay();accept();bt_state=BT_STATE_CONNECTED;step();bt_state=0;
    check(!tx.active()&&!tx.take(out),"BLE conflict");
    armRelay();accept();radio_online=false;step();check(!tx.active()&&!tx.take(out),"offline cancels relay");
    radio_online=true;
    cmd=relayCommand(2,120);cmd[62]=180;
    check(send(cmd)[13]==0,"extended session");
    cmd[4]=3;check(send(cmd)[13]==0,"extended start");
    for(int i=0;i<120;i++){
        p[36]=i;accept();
        check(tx.take(out)==238,"bounded table receives");
        tx.completed(true);step(1000);
    }
    check(!tx.active() && status()[18]==120,"full table and automatic stop");
}

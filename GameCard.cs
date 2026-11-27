using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class GameCard : Form {
    readonly IntPtr game;
    readonly System.Diagnostics.Process worker;
    readonly string state;
    readonly RichTextBox line = new RichTextBox();
    readonly Label meaning = new Label();
    readonly Label title = new Label();
    readonly FlowLayoutPanel actions = new FlowLayoutPanel();
    readonly Button save = new Button(), pin = new Button(), opacity = new Button();
    readonly Timer timer = new Timer();
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    Dictionary<string,object> context;
    string word;
    bool editing, fixedPosition;
    Point offset = new Point(16,16), drag;
    [StructLayout(LayoutKind.Sequential)] struct RECT {public int l,t,r,b;}
    [DllImport("user32")] static extern bool GetWindowRect(IntPtr h,out RECT rect);
    [DllImport("user32")] static extern bool RegisterHotKey(IntPtr h,int id,uint mod,uint vk);
    [DllImport("user32")] static extern bool UnregisterHotKey(IntPtr h,int id);
    [DllImport("user32")] static extern int GetWindowLong(IntPtr h,int n);
    [DllImport("user32")] static extern int SetWindowLong(IntPtr h,int n,int value);
    [DllImport("user32")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32")] static extern bool IsWindow(IntPtr h);
    [DllImport("user32")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    protected override CreateParams CreateParams {
        get { var p=base.CreateParams;if(!editing)p.ExStyle |= 0x08000000 | 0x20;return p; }
    }
    protected override bool ShowWithoutActivation {get{return !editing;}}
    void StyleMode(){
        const int ignore=0x20, noActivate=0x08000000, layered=0x80000;
        int v=GetWindowLong(Handle,-20)|layered;
        SetWindowLong(Handle,-20,editing?v & ~(ignore|noActivate):v | ignore | noActivate);
        title.Text=editing?"查词 · Esc 返回游戏":"EnglishQuest · Ctrl+Alt+L 查词";
        actions.Visible=meaning.Visible=editing;
        Height=editing?255:108;
    }
    void Toggle(){
        if(editing){editing=false;StyleMode();SetForegroundWindow(game);return;}
        if(!IsIconic(game) && GetForegroundWindow()==game){
            UpdateCard();editing=true;StyleMode();Show();Activate();SetForegroundWindow(Handle);
        }
    }
    protected override void WndProc(ref Message m){if(m.Msg==0x312 && m.WParam.ToInt32()==1)Toggle();base.WndProc(ref m);}
    protected override bool ProcessCmdKey(ref Message msg,Keys key){
        if(editing && key==Keys.Escape){Toggle();return true;}return base.ProcessCmdKey(ref msg,key);
    }
    Dictionary<string,object> Post(string endpoint,object body){
        using(var client=new WebClient()){
            client.Proxy=null; client.Encoding=Encoding.UTF8;
            client.Headers["Content-Type"]="application/json";client.Headers["Origin"]="http://127.0.0.1:17841";
            string response=client.UploadString("http://127.0.0.1:17841/"+endpoint,json.Serialize(body));
            return endpoint=="lookup"?json.Deserialize<Dictionary<string,object>>(response):null;
        }
    }
    void Lookup(){
        if(!editing || context==null)return;
        string term=line.SelectedText.Trim();
        if(term.Length==0){
            int index=line.GetCharIndexFromPosition(line.PointToClient(Cursor.Position));
            foreach(Match m in Regex.Matches(line.Text,"[A-Za-z]+(?:['’-][A-Za-z]+)*")){
                if(index>=m.Index-1 && index<m.Index+m.Length){term=m.Value;break;}
            }
        }
        term=term.Trim().Trim('"', '“', '”', '.', ',', '!', '?', ':', ';').Trim();
        if(term.Length==0)return;
        word=null;
        try{
            var response=Post("lookup",new {word=term});
            var entry=response["entry"] as System.Collections.ArrayList;
            word=entry==null?term:(string)entry[0];
            meaning.Text=entry==null?"未收录 · "+term:word+"  /"+entry[1]+"/  "+entry[2]+"\n"+entry[3];
        }catch(WebException){meaning.Text="无法连接本地学习服务";}
    }
    void UpdateCard(){
        if(worker.HasExited || !IsWindow(game)){Close();return;}
        IntPtr fg=GetForegroundWindow();
        if(IsIconic(game) || (fg!=game && fg!=Handle && !ContainsFocus)){editing=false;Hide();StyleMode();return;}
        RECT r;if(!GetWindowRect(game,out r))return;
        int x=Math.Max(0,Math.Min(offset.X,r.r-r.l-Width)),y=Math.Max(0,Math.Min(offset.Y,r.b-r.t-Height));
        Location=new Point(r.l+x,r.t+y);
        if(!Visible)Show();
        if(editing || !File.Exists(state))return;
        try{
            var next=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(state));
            if(!next.ContainsKey("text")) return;
            context=next;
            string s=(string)next["text"];
            if(line.Text!=s){line.Text=s;word=null;meaning.Text="";}
        }catch(IOException){}catch(ArgumentException){}
    }
    GameCard(IntPtr hwnd,string file,int workerId){
        worker=System.Diagnostics.Process.GetProcessById(workerId);
        game=hwnd;state=file;Text="EnglishQuest Game Card";FormBorderStyle=FormBorderStyle.None;
        ShowInTaskbar=false;StartPosition=FormStartPosition.Manual;Width=460;TopMost=true;Opacity=.92;
        BackColor=Color.FromArgb(23,36,39);ForeColor=Color.WhiteSmoke;Padding=new Padding(9);
        title.Dock=DockStyle.Top;title.Height=26;title.Cursor=Cursors.SizeAll;
        title.MouseDown+=(s,e)=>{drag=title.PointToScreen(e.Location);};
        title.MouseMove+=(s,e)=>{if(editing && !fixedPosition && e.Button==MouseButtons.Left){
            Point p=title.PointToScreen(e.Location);offset.Offset(p.X-drag.X,p.Y-drag.Y);drag=p;UpdateCard();}};
        line.Dock=DockStyle.Top;line.Height=62;line.Font=new Font("Segoe UI",13);line.ReadOnly=true;
        line.BackColor=BackColor;line.ForeColor=ForeColor;line.BorderStyle=BorderStyle.None;line.MouseUp+=(s,e)=>Lookup();
        meaning.Dock=DockStyle.Fill;meaning.AutoEllipsis=true;
        actions.Dock=DockStyle.Bottom;actions.Height=35;actions.ForeColor=Color.Black;
        save.Text="收藏";pin.Text="固定位置";opacity.Text="透明度";
        save.Click+=(s,e)=>{if(word==null || context==null)return;try{
            var data=new Dictionary<string,object>(context);data["word"]=word;Post("save",data);meaning.Text="已收藏 "+word;
        }catch(WebException){meaning.Text="保存失败";}};
        pin.Click+=(s,e)=>{fixedPosition=!fixedPosition;pin.Text=fixedPosition?"解除固定":"固定位置";};
        opacity.Click+=(s,e)=>{Opacity=Opacity>.65?Opacity-.15:.95;};
        actions.Controls.AddRange(new Control[]{save,pin,opacity});
        Controls.Add(meaning);Controls.Add(actions);Controls.Add(line);Controls.Add(title);
        line.Text="等待英文字幕";
        StyleMode();
        if(!RegisterHotKey(Handle,1,0x4003,(uint)Keys.L))throw new InvalidOperationException("Ctrl+Alt+L 已被占用。");
        FormClosed+=(s,e)=>{timer.Stop();UnregisterHotKey(Handle,1);};
        timer.Interval=250;timer.Tick+=(s,e)=>UpdateCard();timer.Start();
    }
    [STAThread] static void Main(string[] args){
        SetThreadDpiAwarenessContext(new IntPtr(-4));Application.EnableVisualStyles();
        if(args.Length!=3)return;
        try{using(var card=new GameCard(new IntPtr(long.Parse(args[0])),args[1],int.Parse(args[2]))){
            card.FormClosed+=(s,e)=>Application.ExitThread();
            Application.Run();
        }}
        catch(Exception e){MessageBox.Show(e.Message,"EnglishQuest");}
    }
}



